<script>
   import { bridge } from "@shared/services/bridge.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";
   import { appConfig } from "@shared/state/config.svelte.js";
   import { basename, folderName } from "@shared/utils.js";
   import { useToolRun } from "@shared/state/useToolRun.svelte.js";
   import { persisted } from "@shared/state/persisted.svelte.js";
   import { usePlan } from "@shared/state/usePlan.svelte.js";
   import { useFileSelection } from "@shared/state/useFileSelection.svelte.js";
   import ProcessingView from "@shared/components/ProcessingView.svelte";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import FileList from "@shared/components/FileList.svelte";
   import BaseFolderPicker from "@shared/components/BaseFolderPicker.svelte";
   import Field from "@shared/ui/Field.svelte";
   import Select from "@shared/ui/Select.svelte";
   import SegmentedControl from "@shared/ui/SegmentedControl.svelte";

   let { goHome } = $props();

   const job = useToolRun("run_merge");

   // ── Estado ──────────────────────────────────────────────────────────────────

   // Preferencias que se recuerdan entre sesiones. El formato guardado se respeta: solo se
   // restablece cuando el USUARIO cambia el tipo (changeMediaType), nunca al montar.
   const cfg = persisted("merge_config", { mediaType: "audio", outputFormat: "mp3" });

   let outputName = $state("");

   const MEDIA_TYPES = [
      { value: "audio", label: "Audio" },
      { value: "video", label: "Video" },
   ];

   // Los archivos con los que se va a trabajar: se detectan en la carpeta base o se eligen a mano.
   const selection = useFileSelection({
      scan: (folder) => bridge.scan_media_folder(folder, cfg.mediaType),
      pick: () =>
         bridge.pick_files(
            (appConfig.mediaExtensions[cfg.mediaType] ?? []).map((ext) => "*" + ext),
            appConfig.baseFolder,
            cfg.mediaType,
         ),
      emptyHint: () => `No se encontraron archivos en ./${cfg.mediaType === "audio" ? "audios" : "videos"}`,
      onLoaded: () => {
         if (!outputName) outputName = folderName(appConfig.baseFolder);
      },
   });

   const fileInfos = $derived(selection.files);

   // ── Derivados ────────────────────────────────────────────────────────────────

   const formatOptions = $derived(appConfig.outputFormats[cfg.mediaType] ?? []);

   // Si lo guardado no es válido para el tipo actual (config manipulada o corrupta), se usa el primero.
   const outputFormat = $derived(formatOptions.includes(cfg.outputFormat) ? cfg.outputFormat : (formatOptions[0] ?? ""));

   const effectiveName = $derived(outputName.trim() || folderName(appConfig.baseFolder));

   // ── Cambio de tipo ───────────────────────────────────────────────────────────

   // Al cambiar entre audio y video se restablece el formato y se descartan los archivos.
   // Es una acción del usuario y no un efecto: así no corre al montar ni pisa lo guardado.
   // (El tipo ya lo actualizó el selector; esto solo hace lo que depende de él.)
   function changeMediaType(type) {
      cfg.outputFormat = appConfig.outputFormats[type]?.[0] ?? "";
      selection.clear();
   }

   // ── Carpeta base ─────────────────────────────────────────────────────────────

   // BaseFolderPicker ya guardó la carpeta: el nombre vuelve a ser el de la carpeta nueva.
   async function onBaseFolderPicked(folder) {
      outputName = "";
      await selection.loadFromFolder(folder);
   }

   // ── Plan ─────────────────────────────────────────────────────────────────────

   // Opciones que se le envían al backend, o null si todavía no hay con qué planificar.
   // El backend decide dónde queda el resultado (junto al primer archivo), limpia el nombre
   // y descarta de la lista el merge anterior si estaba entre las entradas.
   const planOptions = $derived.by(() => {
      if (fileInfos.length < 2 || !effectiveName || !outputFormat) return null;
      return {
         file_paths: fileInfos.map((f) => f.path),
         output_name: effectiveName,
         output_format: outputFormat,
         media_type: cfg.mediaType,
         durations: fileInfos.map((f) => (f.duration_seconds > 0 ? f.duration_seconds : null)),
      };
   });

   // plan = { output_path, output_name, files, excluded, total_duration, chapters } | null
   const planState = usePlan(() => planOptions, (options) => bridge.plan_merge(options));
   const plan = $derived(planState.value);
   const planError = $derived(planState.error);
   const planPending = $derived(planState.pending);

   const excludedNames = $derived((plan?.excluded ?? []).map((path) => basename(path)));

   // Filas de ProcessingView: los archivos que REALMENTE se unen (sin el merge anterior).
   const processingFiles = $derived.by(() => {
      const sizeByPath = new Map(fileInfos.map((f) => [f.path, f.size_mb]));
      return (plan?.files ?? []).map((f) => ({
         name: f.name,
         size_mb: sizeByPath.get(f.path) ?? 0,
         duration_seconds: f.duration,
         path: f.path,
      }));
   });

   // ── Validación ───────────────────────────────────────────────────────────────

   // No se puede ejecutar mientras haya una consulta de plan en vuelo: el plan que se ve
   // podría no corresponder todavía a lo que el usuario acaba de cambiar.
   const canRun = $derived(!!plan && !planPending && !progress.running);

   // ── Ejecutar ─────────────────────────────────────────────────────────────────

   async function run() {
      if (!canRun) return;
      await job.start(planOptions);
   }
</script>

{#if job.processing}
   <ProcessingView
      title="Merge"
      {goHome}
      fileInfos={processingFiles}
      outputPath={plan?.output_path ?? ""}
      onCancel={job.cancel}
      onBack={job.back}
   />
{:else}
   <div class="flex h-full flex-col">
      <ViewHeader title="Merge" {goHome} />

      <main class="flex flex-1 flex-col items-center overflow-y-auto px-8 py-10">
         <div class="flex w-full max-w-lg flex-col gap-5">
            <!-- Tipo: define qué carpeta se escanea (./audios o ./videos) y los formatos -->
            <Field label="Tipo" help="Audio busca en ./audios y Video en ./videos. Al cambiarlo se vacía la lista.">
               <SegmentedControl
                  label="Tipo"
                  size="sm"
                  options={MEDIA_TYPES}
                  bind:value={cfg.mediaType}
                  onchange={changeMediaType}
                  fill
               />
            </Field>

            <BaseFolderPicker onPick={onBaseFolderPicked} />

            <FileList
               fileInfos={selection.files}
               autoHint={selection.hint}
               loading={selection.loading}
               height="fixed"
               onPickFiles={selection.pickFiles}
               onRemove={selection.remove}
               emptyText={appConfig.baseFolder
                  ? `No se encontraron ${cfg.mediaType === "audio" ? "audios en ./audios" : "videos en ./videos"}`
                  : "Selecciona una carpeta base primero"}
            />

            <!-- Salida: nombre y formato -->
            <div class="grid grid-cols-1 gap-4 border-t border-white/5 pt-4 sm:grid-cols-3">
               <Field
                  label="Nombre de salida"
                  for="merge-output-name"
                  class="min-w-0 sm:col-span-2"
                  help="Nombre del archivo unido. Si lo dejas vacío se usa el de la carpeta base. Se guarda junto al primer archivo."
               >
                  <input
                     id="merge-output-name"
                     type="text"
                     bind:value={outputName}
                     placeholder={folderName(appConfig.baseFolder) || "nombre"}
                     class="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white placeholder-white/20 outline-none transition-colors focus:border-indigo-500/50"
                  />
               </Field>

               <Field
                  label="Formato de salida"
                  for="merge-output-format"
                  class="min-w-0"
                  help="Contenedor del archivo final. Los capítulos se incrustan con el nombre de cada archivo."
               >
                  <Select
                     id="merge-output-format"
                     value={outputFormat}
                     options={formatOptions.map((fmt) => ({ value: fmt, label: "." + fmt }))}
                     onchange={(v) => (cfg.outputFormat = v)}
                  />
               </Field>
            </div>

            <!-- Línea reservada aunque no haya plan todavía: así no empuja el botón al llegar. -->
            <span class="min-h-4 truncate text-xs text-white/20">{plan ? `→ ${plan.output_name}` : ""}</span>
            <!-- Botón -->
            <button
               class="w-full rounded-lg bg-indigo-600 py-2.5 text-sm font-medium
                 text-white transition-colors hover:bg-indigo-500
                 disabled:opacity-30 disabled:cursor-not-allowed"
               onclick={run}
               disabled={!canRun}
            >
               Ejecutar merge
            </button>

            <!-- Lo que llega con el plan va DEBAJO del botón: así, al aparecer, no mueve nada de arriba. -->
            {#if excludedNames.length}
               <span class="text-xs text-yellow-400">
                  Se excluirá del merge: {excludedNames.join(", ")} (es el archivo de salida)
               </span>
            {/if}

            {#if planError}
               <span role="alert" class="text-xs text-red-400 break-words">{planError}</span>
            {/if}
         </div>
      </main>
   </div>
{/if}
