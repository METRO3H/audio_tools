<script>
   import { bridge } from "@shared/services/bridge.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";
   import { appConfig } from "@shared/state/config.svelte.js";
   import { useToolRun } from "@shared/state/useToolRun.svelte.js";
   import { useTranslationAssets } from "@shared/state/useTranslationAssets.svelte.js";
   import { useFileSelection } from "@shared/state/useFileSelection.svelte.js";

   import TranslateChaptersProcessingView from "@translate/chapters/TranslateChaptersProcessingView.svelte";
   import TranslateChaptersPreviewView from "@translate/chapters/TranslateChaptersPreviewView.svelte";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import ExecutionModeGate from "@shared/components/ExecutionModeGate.svelte";
   import FileList from "@shared/components/FileList.svelte";
   import TranslationSettings from "@shared/components/TranslationSettings.svelte";
   import TranslationContextBar from "@shared/components/TranslationContextBar.svelte";
   import { persisted } from "@shared/state/persisted.svelte.js";

   // target: dónde se ejecuta (lo elige TranslateView, una vez para las tres tools).
   let { goHome, target } = $props();

   const job = useToolRun("run_translate_chapters");

   // ── Archivos (cola) ──────────────────────────────────────────────────────────
   const selection = useFileSelection({
      pick: () =>
         bridge.pick_files(
            ["*.mp3", "*.wav", "*.m4a", "*.mp4", "*.mkv", "*.avi", "*.mov", "*.webm"],
            appConfig.baseFolder,
            "audio",
         ),
      emptyHint: "Selecciona uno o más archivos con capítulos embebidos",
   });
   const fileInfos = $derived(selection.files);

   // ── Estado ───────────────────────────────────────────────────────────────────

   let publisherInfo = $state("");

   // Idioma de origen, prompt de capítulos, glossary y prompt extractor (ver useTranslationAssets).
   const langConfig = persisted("translate_chapters_config", { selectedLanguage: "" });
   const assets = useTranslationAssets({ kind: "chapters", config: langConfig });

   let models = $state([]);
   let settings = $state(undefined); // lo llena TranslationSettings (bind:settings)

   // Vista previa: null mientras se traduce; {files:[...]} apenas llega
   // audiotools:translation:preview_ready, ANTES de que llegue el audiotools:done del job (ver
   // core/translation/job.py). No se usa progress.success para decidir qué mostrar durante
   // job.processing: previewData es justo esa señal.
   let previewData = $state(null);

   function onPreviewReady(e) {
      previewData = e.detail;
   }
   window.addEventListener("audiotools:translation:preview_ready", onPreviewReady);
   $effect(() => () => window.removeEventListener("audiotools:translation:preview_ready", onPreviewReady));

   function backToForm() {
      previewData = null;
      job.back();
   }

   // ── Lista de modelos ─────────────────────────────────────────────────────────
   $effect(() => {
      if (target.mode === "local") {
         (async () => {
            models = await bridge.list_translation_models();
         })();
      } else if (target.mode === "remote" && target.remote) {
         models = target.remote.models;
      }
   });

   // ── Derivados ────────────────────────────────────────────────────────────────

   const canRun = $derived(fileInfos.length > 0 && !!settings?.selectedModel && !progress.running);

   // ── Ejecutar ─────────────────────────────────────────────────────────────────

   async function run() {
      if (!canRun) return;
      previewData = null;
      await job.start({
         file_paths: fileInfos.map((f) => f.path),
         raw_publisher_info: publisherInfo,
         base_prompt: assets.prompt,
         glossary: assets.glossary,
         model: settings.selectedModel,
         n_gpu_layers: settings.nGpuLayers,
         n_ctx: settings.nCtx,
         temperature: settings.temperature,
         target: target.target,
      });
   }
</script>

{#if target.mode === null}
   <ExecutionModeGate
      title="Capítulos"
      {goHome}
      backLabel="Translate"
      {target}
      remoteTitle="Traducir en remoto"
      remoteDescription="Usa el server mediador de la red para traducir sin cargar el modelo en esta PC."
      localTitle="Traducir en esta PC"
      localDescription="Carga el modelo localmente, como siempre."
   />
{:else if job.processing}
   {#if previewData}
      <TranslateChaptersPreviewView files={previewData.files} onDiscard={backToForm} {goHome} />
   {:else}
      <TranslateChaptersProcessingView {goHome} {fileInfos} onCancel={job.cancel} />
   {/if}
{:else}
   <div class="flex h-full flex-col">
      <ViewHeader title={target.mode === "remote" ? "Capítulos (remoto)" : "Capítulos"} {goHome} backLabel="Translate" />

      <main class="flex flex-1 flex-col items-center overflow-y-auto px-8 py-10">
         <div class="flex w-full max-w-lg flex-col gap-5">
            <button
               class="self-start text-xs text-white/30 hover:text-white transition-colors cursor-pointer"
               onclick={target.change}
            >
               ← Cambiar modo (local/remoto)
            </button>

            <FileList
               fileInfos={selection.files}
               autoHint={selection.hint}
               onPickFiles={selection.pickFiles}
               onRemove={selection.remove}
               loading={selection.loading}
               height="fixed"
               label="Archivos"
               emptyText="Selecciona uno o más archivos con capítulos embebidos"
            />

            <TranslationSettings
               {target}
               {models}
               storageKey="translate_chapters"
               bind:settings
               noModelsLabel={target.mode === "remote" ? "Sin modelos en el mediador" : "Sin modelos en /models"}
               remoteNoModelsHint="Este mediador no tiene ningún .gguf copiado en translation_models/ todavía."
            />

            <TranslationContextBar
               {assets}
               bind:publisherInfo
               infoPlaceholder="Pega la descripción / ficha del trabajo — ideal si describe cada capítulo por separado"
            />

            <p class="text-[11px] text-white/25">
               No se escribe nada hasta confirmar la vista previa — los archivos originales no se tocan hasta ese paso.
            </p>

            <button
               class="w-full rounded-lg bg-indigo-600 py-2.5 text-sm font-medium text-white transition-colors
                  hover:bg-indigo-500 disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer"
               onclick={run}
               disabled={!canRun}
            >
               Traducir capítulos
            </button>
         </div>
      </main>
   </div>
{/if}
