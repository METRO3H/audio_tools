<script>
   /**
    * TranslateProgressPanel.svelte
    * ──────────────────────────────
    * El cuerpo del progreso de Translate SRT, sin encabezado ni botones de resultado: checklist de
    * pasos (work info, título, traducción), progreso por líneas y por archivo, y los tres modales
    * de detalle (stream de un archivo, stream de todos y prompt completo).
    *
    * Lo usan TranslateProcessingView (la tool sola) y el modal de detalle del Pipeline.
    *
    * Props:
    *   run        el estado en vivo (useSrtProgress / createSrtProgress)
    *   viewer     el StreamViewer compartido con quien abre el modal de prompt
    *   fileInfos  [{ name, path, size_mb, duration_seconds }] en el orden del job
    */
   import { progress } from "@shared/state/progress.svelte.js";
   import { formatDuration } from "@shared/utils.js";

   import FileInfoRow from "@shared/components/FileInfoRow.svelte";
   import ProgressBar from "@shared/ui/ProgressBar.svelte";
   import Spinner from "@shared/ui/Spinner.svelte";
   import StreamModal from "@translate/srt/StreamModal.svelte";
   import SystemPromptModal from "@translate/srt/SystemPromptModal.svelte";

   let { run, viewer, fileInfos = [] } = $props();
</script>

{#if viewer.showPromptModal}
   <SystemPromptModal
      {viewer}
      {fileInfos}
      systemPrompt={run.systemPrompt}
      sections={run.systemPromptSections}
      inputLogs={run.fileInputLogs}
      onClose={() => (viewer.showPromptModal = false)}
   />
{/if}

{#if viewer.openFileStream !== null}
   <StreamModal
      {viewer}
      {fileInfos}
      streamLogs={run.fileStreamLogs}
      inputLogs={run.fileInputLogs}
      onClose={() => (viewer.openFileStream = null)}
   />
{/if}

{#if viewer.showAllStreamsModal}
   <StreamModal
      all
      {viewer}
      {fileInfos}
      streamLogs={run.fileStreamLogs}
      inputLogs={run.fileInputLogs}
      onClose={() => (viewer.showAllStreamsModal = false)}
   />
{/if}

<!-- Checklist de fases -->
<div class="flex items-center justify-center gap-2 shrink-0">
   {#each run.steps as s (s.key)}
      <button
         onclick={() => run.selectTab(s.key)}
         class="flex items-center gap-2 rounded-lg border px-4 py-2 transition-all duration-200
            {run.activeTab === s.key ? 'opacity-100 scale-[1.04]' : 'opacity-45 hover:opacity-75'}
            {s.status === 'done'
            ? 'border-emerald-500/20 bg-emerald-500/5'
            : s.status === 'active'
              ? 'border-indigo-500/30 bg-indigo-500/5'
              : s.status === 'skipped'
                ? 'border-white/5 bg-white/3'
                : s.status === 'cancelled'
                  ? 'border-red-500/20 bg-red-500/5'
                  : 'border-white/5 bg-white/3'}"
         style={run.activeTab === s.key ? "box-shadow: 0 0 0 1.5px rgba(129,140,248,0.55);" : ""}
      >
         <span class="flex w-4 items-center justify-center">
            {#if s.status === "done"}
               <span class="text-emerald-400 text-xs">✓</span>
            {:else if s.status === "active"}
               <Spinner size={12} duration="1.5s" />
            {:else if s.status === "skipped"}
               <span class="text-white/20 text-xs">—</span>
            {:else if s.status === "cancelled"}
               <span class="text-red-400 text-xs">✕</span>
            {:else}
               <span class="text-white/15 text-xs">○</span>
            {/if}
         </span>
         <span class="text-xs {s.status === 'pending' ? 'text-white/30' : 'text-white/70'}">{s.label}</span>
      </button>
   {/each}
</div>

<!-- Contenido del tab activo -->
<div class="flex flex-1 flex-col min-h-0">
   {#if run.activeTab === "work_info"}
      {#if run.stepStatus("work_info") === "skipped"}
         <div class="flex flex-1 items-center justify-center text-xs text-white/25">
            No se dio info del publisher — paso omitido
         </div>
      {:else}
         <textarea
            readonly
            value={run.workInfoText}
            placeholder="Esperando al modelo..."
            class="flex-1 resize-none rounded-lg border border-white/10 bg-white/5 p-3
               text-xs text-white/70 font-mono outline-none"
            style="scrollbar-width: thin; scrollbar-color: rgba(255,255,255,0.1) transparent;"
         ></textarea>
      {/if}
   {:else if run.activeTab === "title"}
      {#if run.stepStatus("title") === "skipped"}
         <div class="flex flex-1 items-center justify-center text-xs text-white/25">
            No se dio título original — paso omitido
         </div>
      {:else}
         <textarea
            readonly
            value={run.titleText}
            placeholder="Esperando al modelo..."
            class="flex-1 resize-none rounded-lg border border-white/10 bg-white/5 p-3
               text-xs text-white/70 font-mono outline-none"
            style="scrollbar-width: thin; scrollbar-color: rgba(255,255,255,0.1) transparent;"
         ></textarea>
      {/if}
   {:else if run.activeTab === "blocks"}
      <div class="flex flex-1 flex-col gap-4 min-h-0">
         <!-- Progreso global -->
         <div class="flex flex-col gap-2 shrink-0">
            <button
               class="flex items-center justify-between text-left rounded-lg -mx-2 px-2 py-1 transition-colors hover:bg-white/5"
               onclick={() => (viewer.showAllStreamsModal = true)}
               title="Ver el stream del modelo para todos los archivos"
            >
               <span class="text-3xl font-semibold tabular-nums text-white">
                  {run.globalPercent}<span class="text-lg text-white/30">%</span>
               </span>
               <span class="text-xs text-white/40 tabular-nums">
                  {run.linesGlobalDone}/{run.linesGlobalTotal} líneas
                  {#if run.queueElapsedDisplay > 0}
                     <span class="ml-2 text-white/25">· {formatDuration(run.queueElapsedDisplay)}</span>
                  {/if}
                  {#if run.cancelling}<span class="text-red-400/70 ml-2">deteniendo...</span>{/if}
               </span>
            </button>
            <ProgressBar
               value={run.linesGlobalTotal > 0 ? run.linesGlobalDone / run.linesGlobalTotal : 0}
               running={progress.running}
               success={progress.success}
            />
         </div>

         <!-- Lista de archivos -->
         <div
            class="flex-1 overflow-y-auto min-h-0"
            style="scrollbar-width: thin; scrollbar-color: rgba(255,255,255,0.1) transparent;"
         >
            <div class="flex flex-col gap-2 pr-1">
               {#each fileInfos as file, i (file.path)}
                  <FileInfoRow
                     name={file.name}
                     sizeMb={file.size_mb}
                     duration={file.duration_seconds}
                     progress={run.fileProgress(i)}
                     active={run.isFileActive(i)}
                     done={run.isFileDone(i)}
                     elapsedSeconds={run.fileElapsed(i)}
                     onRowClick={() => (viewer.openFileStream = i)}
                  />
               {/each}
            </div>
         </div>
      </div>
   {/if}
</div>
