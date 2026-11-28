<script>
   import { bridge } from "@shared/services/bridge.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";
   import { appConfig } from "@shared/state/config.svelte.js";
   import { useToolRun } from "@shared/state/useToolRun.svelte.js";
   import { useTranslationAssets } from "@shared/state/useTranslationAssets.svelte.js";

   import TranslateProcessingView from "@translate/srt/TranslateProcessingView.svelte";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import ExecutionModeGate from "@shared/components/ExecutionModeGate.svelte";
   import BaseFolderPicker from "@shared/components/BaseFolderPicker.svelte";
   import FileList from "@shared/components/FileList.svelte";
   import Field from "@shared/ui/Field.svelte";
   import TranslationSettings from "@shared/components/TranslationSettings.svelte";
   import TranslationContextBar from "@shared/components/TranslationContextBar.svelte";
   import { persisted } from "@shared/state/persisted.svelte.js";

   // target: dónde se ejecuta (lo elige TranslateView, una vez para las tres tools).
   let { goHome, target } = $props();

   const job = useToolRun("run_translate");

   // ── Estado ───────────────────────────────────────────────────────────────────

   let fileInfos = $state([]); // [{name, path, size_mb, duration_seconds}]
   let autoHint = $state("");

   // Idioma/subcarpeta: independientes del modo (local/remoto) — a diferencia de modelo/GPU/
   // ctx/temperatura (ver TranslationSettings), estos no se duplican por modo.
   const langConfig = persisted("translate_srt_config", { selectedLanguage: "", outputSubfolder: "english" });

   let rawTitle = $state("");
   let rawPublisherInfo = $state("");

   // Idioma de origen, prompt de .srt, glossary y prompt extractor (ver useTranslationAssets).
   const assets = useTranslationAssets({ kind: "srt", config: langConfig });

   let models = $state([]);
   // selectedModel/nGpuLayers/nCtx/temperature viven en `settings`, que llena
   // TranslationSettings (bind:settings más abajo) — ver ese componente para
   // el porqué de guardarlos por separado según el modo.
   let settings = $state(undefined);

   // ── Lista de modelos ─────────────────────────────────────────────────────────
   // Local: escanea el disco (bridge). Remoto: ya viene en target.remote.models, no hay nada
   // que pedirle a nadie (lo pidió useExecutionTarget al consultar al mediador). La config
   // (selectedModel/nGpuLayers/nCtx/temperature) y su persistencia por modo las maneja
   // TranslationSettings — ver bind:settings más abajo.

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

   const outputPath = $derived(
      appConfig.baseFolder ? `${appConfig.baseFolder}\\transcriptions\\${langConfig.outputSubfolder}` : "",
   );

   const canRun = $derived(
      fileInfos.length > 0 && !!appConfig.baseFolder && !!settings?.selectedModel && !progress.running,
   );

   // ── Carga / auto-scan ────────────────────────────────────────────────────────

   async function loadSrt(folder) {
      const result = await bridge.scan_translate_input(folder);
      if (result.error) {
         fileInfos = [];
         autoHint = `⚠ ${result.error}`;
         return;
      }
      const infos = await Promise.all(result.files.map((p) => bridge.get_file_info(p)));
      fileInfos = infos.map((info, i) => ({ ...info, path: result.files[i] }));
      autoHint = `✓ ${infos.length} archivo(s) detectados en transcriptions/${result.source}`;

      // La carpeta detectada (transcriptions/<idioma>) dice de qué idioma son los .srt.
      await assets.ready;
      if (assets.languages.includes(result.source) && assets.language !== result.source) {
         await assets.selectLanguage(result.source);
      }
   }

   async function pickFiles() {
      const paths = await bridge.pick_files(["*.srt"], appConfig.baseFolder, "subtitles");
      if (!paths.length) return;
      const infos = await Promise.all(paths.map((p) => bridge.get_file_info(p)));
      fileInfos = infos.map((info, i) => ({ ...info, path: paths[i] }));
      autoHint = "";
   }

   function removeFile(path) {
      fileInfos = fileInfos.filter((f) => f.path !== path);
   }

   // ── Ejecutar ─────────────────────────────────────────────────────────────────

   async function run() {
      if (!canRun) return;
      await job.start({
         file_paths: fileInfos.map((f) => f.path),
         base_folder: appConfig.baseFolder,
         output_subfolder: langConfig.outputSubfolder,
         raw_title: rawTitle,
         raw_publisher_info: rawPublisherInfo,
         base_prompt: assets.prompt,
         glossary: assets.glossary,
         model: settings.selectedModel,
         n_gpu_layers: settings.nGpuLayers,
         n_ctx: settings.nCtx,
         temperature: settings.temperature,
         source_language: assets.language,
         target: target.target,
      });
   }
</script>

{#if target.mode === null}
   <ExecutionModeGate
      title="Translate"
      {goHome}
      backLabel="Translate"
      {target}
      remoteTitle="Traducir en remoto"
      remoteDescription="Usa el server mediador de la red para traducir sin cargar el modelo en esta PC."
      localTitle="Traducir en esta PC"
      localDescription="Carga el modelo localmente, como siempre."
   />
{:else if job.processing}
   <TranslateProcessingView {goHome} {fileInfos} {outputPath} onCancel={job.cancel} onBack={job.back} />
{:else}
   <div class="flex h-full flex-col">
      <ViewHeader
         title={target.mode === "remote" ? "Subtítulos .srt (remoto)" : "Subtítulos .srt"}
         {goHome}
         backLabel="Translate"
      />

      <main class="flex flex-1 flex-col items-center overflow-y-auto px-8 py-10">
         <div class="flex w-full max-w-lg flex-col gap-5">
            <button
               class="self-start text-xs text-white/30 hover:text-white transition-colors cursor-pointer"
               onclick={target.change}
            >
               ← Cambiar modo (local/remoto)
            </button>

            <!-- Carpeta base -->
            <BaseFolderPicker onPick={loadSrt} />

            <!-- Archivos -->
            <FileList
               {fileInfos}
               {autoHint}
               height="fixed"
               label="Archivos .srt"
               onPickFiles={pickFiles}
               onRemove={removeFile}
               emptyText={appConfig.baseFolder ? "No se encontraron .srt" : "Selecciona una carpeta base primero"}
            />

            <TranslationSettings
               {target}
               {models}
               storageKey="translate_srt"
               bind:settings
               noModelsLabel={target.mode === "remote" ? "Sin modelos en el mediador" : "Sin modelos en /models"}
               remoteNoModelsHint="Este mediador no tiene ningún .gguf copiado en translation_models/ todavía."
            />

            <TranslationContextBar {assets} bind:publisherInfo={rawPublisherInfo} withTitle bind:title={rawTitle} />

            <!-- Carpeta de salida -->
            <Field
               label="Subcarpeta de salida"
               for="outSub"
               help="Las traducciones se guardan en ./transcriptions/[subcarpeta], con el mismo nombre que cada .srt."
            >
               <input
                  id="outSub"
                  type="text"
                  bind:value={langConfig.outputSubfolder}
                  placeholder="english"
                  class="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white placeholder-white/20 outline-none transition-colors focus:border-indigo-500/50"
               />
               <!-- Línea reservada aunque no haya carpeta base: así no empuja lo de abajo al elegirla. -->
               <span class="min-h-4 truncate text-xs text-white/20">{outputPath ? `→ ${outputPath}` : ""}</span>
            </Field>

            <!-- Botón -->
            <button
               class="w-full rounded-lg bg-indigo-600 py-2.5 text-sm font-medium
                 text-white transition-colors hover:bg-indigo-500 cursor-pointer
                 disabled:opacity-30 disabled:cursor-not-allowed"
               onclick={run}
               disabled={!canRun}
            >
               Ejecutar traducción
            </button>
         </div>
      </main>
   </div>
{/if}
