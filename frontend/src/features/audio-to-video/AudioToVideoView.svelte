<script>
   import { bridge } from "@shared/services/bridge.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";
   import { appConfig } from "@shared/state/config.svelte.js";
   import { useToolRun } from "@shared/state/useToolRun.svelte.js";
   import { persisted } from "@shared/state/persisted.svelte.js";
   import { usePlan } from "@shared/state/usePlan.svelte.js";
   import { useFileSelection } from "@shared/state/useFileSelection.svelte.js";
   import HoverCard from "@shared/ui/HoverCard.svelte";
   import Field from "@shared/ui/Field.svelte";
   import SegmentedControl from "@shared/ui/SegmentedControl.svelte";
   import BaseFolderPicker from "@shared/components/BaseFolderPicker.svelte";
   import ProcessingView from "@shared/components/ProcessingView.svelte";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import FileList from "@shared/components/FileList.svelte";
   import { basename } from "@shared/utils.js";
   import AudioToVideoOptionsFields from "./AudioToVideoOptionsFields.svelte";
   import { A2V_DEFAULT_CFG, BACKGROUND_MODES, audioToVideoBackendOptions, resolveAudioToVideo } from "./audioToVideoOptions.js";
   let { goHome } = $props();

   const job = useToolRun("run_audio_to_video");

   // ── Estado ───────────────────────────────────────────────────────────────────

   let imageInfo = $state(null); // { path, name, optimized }
   let imageHint = $state("");

   // Los audios con los que se va a trabajar: se detectan en la carpeta base (./audios/parts o
   // ./audios) o se eligen a mano.
   const selection = useFileSelection({
      scan: (folder) => bridge.scan_audio_parts_or_audios(folder),
      pick: () =>
         bridge.pick_files(
            (appConfig.mediaExtensions.audio ?? []).map((ext) => "*" + ext),
            appConfig.baseFolder,
            "audio",
         ),
      emptyHint: "No se encontraron audios",
      formatDetected: (n, result) => `✓ ${n} audio(s) detectados desde ${result.source}`,
   });

   const fileInfos = $derived(selection.files);

   // Fondo slideshow: todas las imágenes de ./images (las originales: el video las reescala), o las
   // que se elijan a mano, en orden alfabético.
   const slides = useFileSelection({
      scan: (folder) => bridge.scan_images(folder),
      pick: () => bridge.pick_files(["*.jpg", "*.jpeg", "*.png", "*.webp"], appConfig.baseFolder, "image"),
      emptyHint: "No se encontraron imágenes en ./images",
      formatDetected: (n) => `✓ ${n} imagen(es) para el slideshow`,
   });

   // Preferencias que se recuerdan entre sesiones. `encoder: null` = "el mejor disponible":
   // solo se guarda un encoder cuando el USUARIO lo elige, y uno guardado se respeta al montar
   // (la detección ya no lo pisa). Lo guardado que no sirva (config manipulada, GPU que ya no
   // está) se resuelve más abajo sin tocar lo guardado.
   const cfg = persisted("audio_to_video_config", { ...A2V_DEFAULT_CFG });

   // Lo que el backend sabe codificar (encoders, presets, fps, resoluciones).
   const caps = $derived(appConfig.videoEncoding);

   // ── Encoders disponibles en esta máquina ─────────────────────────────────────

   let availableEncoders = $state({ cpu: true });
   let detectingEncoders = $state(true);
   let detectError = $state("");

   $effect(() => {
      Promise.resolve()
         .then(() => bridge.detect_encoders())
         .then((result) => {
            availableEncoders = result;
         })
         .catch((err) => {
            detectError = `No se pudieron detectar los encoders (${err instanceof Error ? err.message : err}). Solo se ofrece CPU.`;
         })
         .finally(() => {
            detectingEncoders = false;
         });
   });

   // Valores efectivos (ver audioToVideoOptions.js, que comparte con los pasos del Pipeline).
   const eff = $derived(resolveAudioToVideo(cfg, caps, { available: availableEncoders, detecting: detectingEncoders }));
   const resolution = $derived(eff.resolution);

   // ── Carga ────────────────────────────────────────────────────────────────────

   async function loadAll(folder) {
      await Promise.all([selection.loadFromFolder(folder), loadImage(folder), slides.loadFromFolder(folder)]);
   }

   // Si se cambia de carpeta mientras una búsqueda sigue en curso, solo cuenta la última.
   let imageLoad = 0;

   async function loadImage(folder) {
      const mine = ++imageLoad;
      const result = await bridge.scan_images_folder(folder);
      if (mine !== imageLoad) return;
      if (!result) {
         imageInfo = null;
         imageHint = "⚠ No se encontró imagen en ./images — se usará fondo negro";
         return;
      }
      imageInfo = result;
      imageHint = result.optimized ? `✓ Imagen optimizada: ${result.name}` : `✓ Imagen detectada: ${result.name}`;
   }

   // La imagen elegida a mano se usa tal cual: no se vuelve a escanear la carpeta (el escaneo
   // optimiza imágenes y su resultado se descartaba).
   async function pickImage() {
      const path = await bridge.pick_image(appConfig.baseFolder);
      if (!path) return;
      imageLoad++; // una detección automática que siga en curso no debe pisar esta elección
      imageInfo = { path, name: basename(path), optimized: false };
      imageHint = `✓ Imagen seleccionada: ${basename(path)}`;
   }

   function clearImage() {
      imageLoad++;
      imageInfo = null;
      imageHint = "Sin imagen — se usará fondo negro";
   }

   // ── Plan ─────────────────────────────────────────────────────────────────────

   // Opciones que se le envían al backend, o null si todavía no hay con qué planificar.
   // El backend decide dónde queda cada video, detecta nombres repetidos y avisa de los
   // videos que ya existen.
   const planOptions = $derived.by(() => {
      if (!fileInfos.length || !appConfig.baseFolder || !caps.encoders.length) return null;
      if (eff.slideshow && (!slides.files.length || eff.slideshowProblem)) return null;
      return {
         file_paths: fileInfos.map((f) => f.path),
         base_folder: appConfig.baseFolder,
         background_image: eff.slideshow ? null : (imageInfo?.path ?? null),
         ...(eff.slideshow ? { background_images: slides.files.map((f) => f.path) } : {}),
         ...audioToVideoBackendOptions(eff),
         durations: fileInfos.map((f) => (f.duration_seconds > 0 ? f.duration_seconds : null)),
      };
   });

   // plan = { output_dir, files: [{ index, name, path, duration, output, output_name, exists }], total_duration } | null
   const planState = usePlan(() => planOptions, (options) => bridge.plan_audio_to_video(options));
   const plan = $derived(planState.value);
   const planError = $derived(planState.error);
   const planPending = $derived(planState.pending);

   const overwrites = $derived((plan?.files ?? []).filter((f) => f.exists).map((f) => f.output_name));

   // Filas de ProcessingView.
   const processingFiles = $derived.by(() => {
      const sizeByPath = new Map(fileInfos.map((f) => [f.path, f.size_mb]));
      return (plan?.files ?? []).map((f) => ({
         name: f.name,
         size_mb: sizeByPath.get(f.path) ?? 0,
         duration_seconds: f.duration,
         path: f.path,
      }));
   });

   // No se ejecuta con una consulta de plan en vuelo (el plan que se ve podría no ser el último)
   // ni mientras se detectan los encoders (el que se muestra todavía es provisional).
   const canRun = $derived(!!plan && !planPending && !progress.running && !detectingEncoders);

   // ── Ejecutar ─────────────────────────────────────────────────────────────────

   async function run() {
      if (!canRun) return;
      await job.start(planOptions);
   }
</script>

{#if job.processing}
   <ProcessingView
      title="Audio → Video"
      {goHome}
      fileInfos={processingFiles}
      outputPath={plan?.output_dir ?? ""}
      showOpenFile={false}
      onCancel={job.cancel}
      onBack={job.back}
   />
{:else}
   <div class="flex h-full flex-col">
      <ViewHeader title="Audio → Video" {goHome} />

      <main class="flex flex-1 flex-col items-center overflow-y-auto px-8 py-10">
         <div class="flex w-full max-w-lg flex-col gap-5">
            <BaseFolderPicker onPick={loadAll} />

            <!-- Archivos de audio -->
            <FileList
               fileInfos={selection.files}
               autoHint={selection.hint}
               loading={selection.loading}
               height="fixed"
               onPickFiles={selection.pickFiles}
               onRemove={selection.remove}
               emptyText={appConfig.baseFolder ? "No se encontraron audios" : "Selecciona una carpeta base primero"}
            />

            <Field label="Fondo" help="Imagen fija: una imagen quieta (o negro). Slideshow: todas las imágenes de ./images pasan con un fundido y un movimiento sutil, en ciclo.">
               <SegmentedControl label="Fondo" size="sm" fill value={cfg.backgroundMode} options={BACKGROUND_MODES}
                  onchange={(m) => (cfg.backgroundMode = m)} />
            </Field>

            <!-- Imagen de fondo -->
            {#if !eff.slideshow}
            <div class="flex flex-col gap-1.5">
               <div class="flex items-center justify-between">
                  <span class="flex items-center gap-1.5 text-xs text-white/40">
                     Imagen de fondo
                     <HoverCard text="Se toma la primera imagen de ./images, optimizada si hace falta. Sin imagen, el video usa un fondo negro." />
                  </span>
                  <div class="flex gap-2">
                     <button class="text-xs text-indigo-400 hover:text-indigo-300 transition-colors" onclick={pickImage}>
                        Cambiar
                     </button>
                     {#if imageInfo}
                        <button class="text-xs text-white/30 hover:text-red-400 transition-colors" onclick={clearImage} aria-label="Quitar imagen">
                           Quitar
                        </button>
                     {/if}
                  </div>
               </div>

               <!-- Línea del aviso reservada y caja de alto fijo: detectar la imagen no mueve nada. -->
               <span class="min-h-4 truncate text-xs {imageHint.startsWith('⚠') ? 'text-yellow-400' : 'text-emerald-400'}">
                  {imageHint}
               </span>

               {#if imageInfo}
                  <div
                     class="flex h-10 items-center gap-2 rounded-lg border border-white/10
                        bg-white/5 px-3 text-xs text-white/60"
                  >
                     <span aria-hidden="true">🖼</span>
                     <span class="truncate">{imageInfo.name}</span>
                     {#if imageInfo.optimized}
                        <span class="shrink-0 text-white/30">(optimizada)</span>
                     {/if}
                  </div>
               {:else}
                  <div
                     class="flex h-10 items-center justify-center rounded-lg border border-dashed border-white/10
                        px-3 text-xs text-white/20"
                  >
                     Fondo negro {resolution.replace("x", "×")}
                  </div>
               {/if}
            </div>
            {:else}
               <FileList
                  label="Imágenes del slideshow"
                  height="fixed"
                  fileInfos={slides.files}
                  autoHint={slides.hint}
                  loading={slides.loading}
                  onPickFiles={slides.pickFiles}
                  onRemove={slides.remove}
                  emptyText={appConfig.baseFolder ? "No se encontraron imágenes en ./images" : "Selecciona una carpeta base primero"}
               />
            {/if}

            <AudioToVideoOptionsFields
               {cfg}
               {caps}
               available={availableEncoders}
               detecting={detectingEncoders}
               {detectError}
               hasImage={!!imageInfo}
               showModeSelector={false}
            />

            <!-- Salida: lo que dice el plan -->
            <!-- Línea reservada aunque no haya plan todavía: así no empuja el botón al llegar. -->
            <span class="min-h-4 truncate text-xs text-white/20">{plan ? `→ ${plan.output_dir}` : ""}</span>
            <!-- Botón -->
            <button
               class="w-full rounded-lg bg-indigo-600 py-2.5 text-sm font-medium
                 text-white transition-colors hover:bg-indigo-500
                 disabled:opacity-30 disabled:cursor-not-allowed"
               onclick={run}
               disabled={!canRun}
            >
               Ejecutar Audio → Video
            </button>

            <!-- Lo que llega con el plan va DEBAJO del botón: así, al aparecer, no mueve nada de arriba. -->
            {#if overwrites.length}
               <span class="text-xs text-yellow-400 break-words">
                  Ya existen y se sobrescribirán: {overwrites.slice(0, 3).join(", ")}{overwrites.length > 3
                     ? ` y ${overwrites.length - 3} más`
                     : ""}
               </span>
            {/if}
            {#if planError}
               <span role="alert" class="text-xs text-red-400 break-words">{planError}</span>
            {/if}
         </div>
      </main>
   </div>
{/if}
