<script>
   /**
    * EmbedSubtitlesView.svelte
    * ──────────────────────────
    * Tool "Incrustar subtítulos": agrega a cada video su subtítulo (.srt/.vtt) como pista soft, sin
    * recodificar. Empareja por nombre los videos de ./videos con los subtítulos de
    * ./transcriptions/[carpeta]; la salida va a ./videos/[subcarpeta].
    *
    * Props:
    *   goHome  function — volver al inicio
    */

   import { bridge } from "@shared/services/bridge.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";
   import { appConfig } from "@shared/state/config.svelte.js";
   import { useToolRun } from "@shared/state/useToolRun.svelte.js";
   import { persisted } from "@shared/state/persisted.svelte.js";
   import { usePlan } from "@shared/state/usePlan.svelte.js";
   import { basename } from "@shared/utils.js";
   import ProcessingView from "@shared/components/ProcessingView.svelte";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import BaseFolderPicker from "@shared/components/BaseFolderPicker.svelte";
   import Field from "@shared/ui/Field.svelte";
   import Spinner from "@shared/ui/Spinner.svelte";
   import EmbedSubtitlesFields from "./EmbedSubtitlesFields.svelte";

   let { goHome } = $props();

   const job = useToolRun("run_embed_subtitles");

   const cfg = persisted("embed_subtitles_config", {
      subtitleSubfolder: "english",
      language: "eng",
      outputSubfolder: "",
   });

   // ── Pares ────────────────────────────────────────────────────────────────────

   let pairs = $state([]); // [{ video, subtitle, duration, size_mb }]
   let unmatchedVideos = $state([]);
   let unmatchedSubtitles = $state([]);
   let hint = $state("");
   let loading = $state(false);
   let latest = 0;

   async function withInfo(rawPairs) {
      const infos = await Promise.allSettled(rawPairs.map((p) => bridge.get_file_info(p.video)));
      return rawPairs.map((p, i) => {
         const info = infos[i].status === "fulfilled" ? infos[i].value : null;
         return { ...p, duration: info?.duration_seconds ?? 0, size_mb: info?.size_mb ?? 0 };
      });
   }

   async function applyPairing(result, origin) {
      pairs = await withInfo(result.pairs);
      unmatchedVideos = result.unmatched_videos ?? [];
      unmatchedSubtitles = result.unmatched_subtitles ?? [];
      hint = pairs.length
         ? `✓ ${pairs.length} video(s) con subtítulo${origin ? ` en ${origin}` : ""}`
         : "⚠ Ningún video tiene un subtítulo con el mismo nombre";
   }

   async function scan(folder = appConfig.baseFolder) {
      if (!folder) return;
      const mine = ++latest;
      loading = true;
      try {
         const result = await bridge.scan_embed_subtitles(folder, cfg.subtitleSubfolder.trim() || "english");
         if (mine !== latest) return;
         if (result.error) {
            pairs = [];
            unmatchedVideos = [];
            unmatchedSubtitles = [];
            hint = `⚠ ${result.error}`;
            return;
         }
         await applyPairing(result, `transcriptions/${cfg.subtitleSubfolder.trim() || "english"}`);
      } catch (err) {
         if (mine === latest) hint = `⚠ ${err instanceof Error ? err.message : String(err)}`;
      } finally {
         if (mine === latest) loading = false;
      }
   }

   async function pickManually() {
      const videos = await bridge.pick_files(
         (appConfig.mediaExtensions.video ?? []).map((ext) => "*" + ext),
         appConfig.baseFolder,
         "video",
      );
      if (!videos?.length) return;
      const subtitles = await bridge.pick_files(["*.srt", "*.vtt"], appConfig.baseFolder, "subtitles");
      if (!subtitles?.length) return;
      latest++;
      await applyPairing(await bridge.pair_embed_subtitles(videos, subtitles), "");
   }

   const unpairedText = $derived(
      [
         unmatchedVideos.length ? `Sin subtítulo: ${unmatchedVideos.map(basename).join(", ")}` : "",
         unmatchedSubtitles.length ? `Subtítulos sin video: ${unmatchedSubtitles.map(basename).join(", ")}` : "",
      ]
         .filter(Boolean)
         .join(" · "),
   );

   function removePair(video) {
      pairs = pairs.filter((p) => p.video !== video);
   }

   // ── Plan ─────────────────────────────────────────────────────────────────────

   const planOptions = $derived.by(() => {
      if (!pairs.length || !appConfig.baseFolder) return null;
      return {
         base_folder: appConfig.baseFolder,
         pairs: pairs.map((p) => ({ video: p.video, subtitle: p.subtitle })),
         language: cfg.language,
         output_subfolder: cfg.outputSubfolder.trim() || null,
         durations: pairs.map((p) => (p.duration > 0 ? p.duration : null)),
      };
   });

   // plan = { output_dir, language, files: [{ name, path, subtitle, duration, output, output_name, exists }], total_duration }
   const planState = usePlan(() => planOptions, (options) => bridge.plan_embed_subtitles(options));
   const plan = $derived(planState.value);
   const planError = $derived(planState.error);
   const planPending = $derived(planState.pending);

   const overwrites = $derived((plan?.files ?? []).filter((f) => f.exists).map((f) => f.output_name));

   const processingFiles = $derived(
      (plan?.files ?? []).map((f, i) => ({
         name: f.name,
         size_mb: pairs[i]?.size_mb ?? 0,
         duration_seconds: f.duration,
         path: f.path,
      })),
   );

   const canRun = $derived(!!plan && !planPending && !progress.running);

   async function run() {
      if (!canRun) return;
      await job.start(planOptions);
   }
</script>

{#if job.processing}
   <ProcessingView
      title="Incrustar subtítulos"
      {goHome}
      fileInfos={processingFiles}
      outputPath={plan?.output_dir ?? ""}
      showOpenFile={false}
      onCancel={job.cancel}
      onBack={job.back}
   />
{:else}
   <div class="flex h-full flex-col">
      <ViewHeader title="Incrustar subtítulos" {goHome} />

      <main class="flex flex-1 flex-col items-center overflow-y-auto px-8 py-10">
         <div class="flex w-full max-w-lg flex-col gap-5">
            <BaseFolderPicker onPick={scan} />

            <Field
               label="Carpeta de subtítulos"
               for="embed-subtitle-subfolder"
               help="Se buscan los subtítulos en ./transcriptions/[carpeta] y se emparejan por nombre con los videos de ./videos."
            >
               <div class="flex gap-2">
                  <input
                     id="embed-subtitle-subfolder"
                     type="text"
                     bind:value={cfg.subtitleSubfolder}
                     onchange={() => scan()}
                     placeholder="english"
                     class="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white placeholder-white/20 outline-none transition-colors focus:border-indigo-500/50"
                  />
                  <button
                     type="button"
                     class="shrink-0 rounded-lg border border-white/10 bg-white/5 px-3 text-xs text-white/60 hover:text-white disabled:opacity-40"
                     onclick={() => scan()}
                     disabled={!appConfig.baseFolder}
                  >
                     Buscar
                  </button>
               </div>
            </Field>

            <!-- Pares video ← subtítulo -->
            <div class="flex flex-col gap-1.5">
               <div class="flex items-center justify-between">
                  <span class="text-xs text-white/40">
                     Videos con subtítulo
                     {#if pairs.length}<span class="text-white/20">({pairs.length})</span>{/if}
                  </span>
                  <button type="button" class="text-xs text-indigo-400 hover:text-indigo-300" onclick={pickManually}>
                     Seleccionar manualmente
                  </button>
               </div>
               <span
                  data-testid="embed-hint"
                  class="min-h-4 truncate text-xs {hint.startsWith('⚠') ? 'text-yellow-400' : 'text-emerald-400'}"
               >{hint}</span>
               <div class="flex h-44 flex-col overflow-y-auto rounded-lg border border-white/10 bg-black/10 p-1.5">
                  {#if loading}
                     <div class="flex flex-1 items-center justify-center gap-2 text-xs text-white/30">
                        <Spinner size={12} /> Buscando...
                     </div>
                  {:else if !pairs.length}
                     <div class="flex flex-1 items-center justify-center text-xs text-white/20">
                        {appConfig.baseFolder ? "Sin pares todavía" : "Selecciona una carpeta base primero"}
                     </div>
                  {:else}
                     <ul class="flex flex-col gap-1">
                        {#each pairs as pair (pair.video)}
                           <li class="flex items-center justify-between gap-2 rounded-lg bg-white/5 px-3 py-1.5 text-xs text-white/60">
                              <span class="min-w-0 truncate">
                                 {basename(pair.video)} <span class="text-white/25">← {basename(pair.subtitle)}</span>
                              </span>
                              <button
                                 type="button"
                                 class="shrink-0 text-white/30 hover:text-red-400"
                                 aria-label="Quitar {basename(pair.video)}"
                                 onclick={() => removePair(pair.video)}
                              >✕</button>
                           </li>
                        {/each}
                     </ul>
                  {/if}
               </div>
               <!-- Línea reservada (truncada; el detalle completo en el title): lo que quedó sin pareja
                    aparece al escanear sin empujar las opciones de abajo. -->
               <span data-testid="embed-unpaired" class="min-h-4 truncate text-xs text-yellow-400" title={unpairedText || undefined}>{unpairedText}</span>
            </div>

            <div class="border-t border-white/5 pt-4">
               <EmbedSubtitlesFields values={cfg} />
            </div>

            <span class="min-h-4 truncate text-xs text-white/20">{plan ? `→ ${plan.output_dir}` : ""}</span>
            <button
               class="w-full rounded-lg bg-indigo-600 py-2.5 text-sm font-medium
                 text-white transition-colors hover:bg-indigo-500
                 disabled:opacity-30 disabled:cursor-not-allowed"
               onclick={run}
               disabled={!canRun}
            >
               Incrustar subtítulos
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
