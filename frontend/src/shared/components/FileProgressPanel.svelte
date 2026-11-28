<script>
   /**
    * FileProgressPanel.svelte
    * ─────────────────────────
    * El cuerpo de la vista de progreso genérica, sin encabezado ni botones de resultado: % global,
    * estado y tiempo, barra, error/aviso del job, la lista de archivos y (con `enableFileLogs`) el
    * modal con los mensajes de cada archivo. Todo sale del store `progress`.
    *
    * Si el job tiene un paso previo compartido (`progress.prepare`, p. ej. el clip del slideshow),
    * se muestra como una fila propia arriba de la lista; mientras corre, los archivos esperan.
    *
    * Lo usan ProcessingView (cada tool sola) y el modal de detalle del Pipeline.
    *
    * Props:
    *   fileInfos       [{ name, size_mb, duration_seconds }] en el orden del job
    *   enableFileLogs  un clic en la fila abre los mensajes de ese archivo (Transcribe)
    *   cancelling      se pidió cancelar y todavía no llegó el `done`
    */
   import ProgressBar from "@shared/ui/ProgressBar.svelte";
   import FileInfoRow from "@shared/components/FileInfoRow.svelte";
   import TranscribeFileLogsModal from "@shared/components/TranscribeFileLogsModal.svelte";
   import Spinner from "@shared/ui/Spinner.svelte";
   import { progress } from "@shared/state/progress.svelte.js";
   import { formatElapsed } from "@shared/utils.js";

   let { fileInfos = [], enableFileLogs = false, cancelling = false } = $props();

   let selectedFileIndex = $state(null);

   function fileStatus(index) {
      if (progress.success === true || index < progress.completed) return "Completado";
      if (progress.preparing) return "En espera";
      if (index === progress.fileIndex && progress.success === false) {
         return progress.cancelled ? "Cancelado" : "Finalizado con error";
      }
      if (progress.running && index === progress.fileIndex) return "Procesando";
      return "En espera";
   }

   // ── Progreso ────────────────────────────────────────────────────────────────

   const percent = $derived(Math.round(progress.value * 100));

   const completedCount = $derived(progress.success === true ? fileInfos.length : progress.completed);

   function isFileDone(i) {
      if (progress.success === true) return true;
      return i < progress.completed;
   }

   function isFileActive(i) {
      if (!progress.running || progress.preparing) return false;
      return i === progress.fileIndex;
   }

   function fileProgress(i) {
      if (progress.preparing && progress.success !== true) return i < progress.completed ? 1 : null;
      if (progress.success === false) {
         if (i < progress.completed) return 1;
         if (i === progress.fileIndex) return progress.fileProgress;
         return null;
      }
      if (progress.success === true) return 1;
      if (i < progress.completed) return 1;
      if (i === progress.fileIndex) return progress.fileProgress;
      return null;
   }

   // ── Estado ──────────────────────────────────────────────────────────────────

   const statusLabel = $derived(
      progress.success === true
         ? "Completado"
         : progress.success === false
           ? progress.cancelled
              ? "Cancelado"
              : "Error"
           : progress.running
             ? cancelling
                ? "Cancelando..."
                : "Procesando..."
             : "",
   );

   const statusColor = $derived(
      progress.success === true
         ? "text-emerald-400"
         : progress.success === false
           ? progress.cancelled
              ? "text-amber-400"
              : "text-red-400"
           : cancelling
             ? "text-amber-400"
             : "text-white/40",
   );
</script>

{#if enableFileLogs && selectedFileIndex !== null}
   <TranscribeFileLogsModal
      name={fileInfos[selectedFileIndex]?.name ?? `Archivo ${selectedFileIndex + 1}`}
      logs={progress.fileLogs[selectedFileIndex] ?? []}
      status={fileStatus(selectedFileIndex)}
      onClose={() => (selectedFileIndex = null)}
   />
{/if}

<!-- Progreso global -->
<div class="flex flex-col gap-3 shrink-0">
   <div class="flex items-center justify-between">
      <div class="flex items-center gap-3">
         <span class="text-4xl font-semibold tabular-nums text-white">
            {percent}<span class="text-xl text-white/30">%</span>
         </span>
         {#if progress.running}
            <Spinner size={28} duration="1.25s" />
         {/if}
      </div>
      <div class="flex items-center gap-3">
         <span class="{statusColor} text-sm font-medium">{statusLabel}</span>
         {#if progress.elapsed > 0}
            <span class="text-xs text-white/30">{formatElapsed(progress.elapsed)}</span>
         {/if}
         <span class="text-sm text-white/40 tabular-nums">
            {completedCount}/{fileInfos.length}
         </span>
      </div>
   </div>

   <ProgressBar
      value={progress.value}
      running={progress.running}
      success={progress.success}
      cancelled={progress.cancelled}
      {cancelling}
   />
</div>

<!-- Error del job (si el backend lo reportó) -->
{#if progress.error}
   <div
      role="alert"
      class="shrink-0 rounded-lg border border-red-500/20 bg-red-500/10 px-4 py-3
             text-xs text-red-300 break-words"
   >
      {progress.error}
   </div>
{/if}

<!-- Aviso del job (terminó bien, pero hay algo que el usuario debe saber) -->
{#if progress.warning}
   <div
      role="status"
      class="shrink-0 rounded-lg border border-amber-500/20 bg-amber-500/10 px-4 py-3
             text-xs text-amber-300 break-words"
   >
      {progress.warning}
   </div>
{/if}

<!-- Lista de archivos -->
<div
   class="flex-1 overflow-y-auto min-h-0"
   style="scrollbar-width: thin; scrollbar-color: rgba(255,255,255,0.1) transparent;"
>
   <div class="flex flex-col gap-2 pr-1">
      {#if progress.prepare}
         <div data-testid="prepare-row">
            <FileInfoRow
               name={progress.prepare.label}
               progress={progress.prepare.value}
               active={progress.running && progress.preparing}
               done={!progress.preparing}
            />
         </div>
      {/if}
      {#each fileInfos as file, i (file.name)}
         <FileInfoRow
            name={file.name}
            sizeMb={file.size_mb}
            duration={file.duration_seconds}
            progress={fileProgress(i)}
            active={isFileActive(i)}
            done={isFileDone(i)}
            onRowClick={enableFileLogs ? () => (selectedFileIndex = i) : null}
         />
      {/each}
   </div>
</div>
