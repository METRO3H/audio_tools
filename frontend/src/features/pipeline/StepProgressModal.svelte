<script>
   /**
    * StepProgressModal.svelte
    * ─────────────────────────
    * El progreso detallado del paso en curso del Pipeline: el mismo cuerpo que muestra la tool
    * cuando se usa sola. Translate usa TranslateProgressPanel (pasos, líneas, streams, prompt) con
    * el estado que pipelineState creó al arrancar el job; el resto, FileProgressPanel (archivos y,
    * en Transcribe, los mensajes de cada uno). Cancelar y Volver no van acá: los maneja la vista
    * del pipeline.
    *
    * Props:
    *   step     el paso (de la ejecución en vivo): sus `items` dan la lista de archivos del job
    *   toolId   la tool del paso
    *   label    el nombre que se muestra
    *   onClose
    */
   import { untrack } from "svelte";
   import { bridge } from "@shared/services/bridge.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";
   import { basename } from "@shared/utils.js";
   import Modal from "@shared/ui/Modal.svelte";
   import LogsModal from "@shared/components/LogsModal.svelte";
   import FileProgressPanel from "@shared/components/FileProgressPanel.svelte";
   import TranslateProgressPanel from "@translate/srt/TranslateProgressPanel.svelte";
   import { StreamViewer } from "@translate/srt/streamViewer.svelte.js";
   import { pipelineProgress } from "./pipelineState.svelte.js";

   let { step, toolId, label, onClose } = $props();

   const viewer = new StreamViewer();
   let showLogs = $state(false);

   const srt = $derived(toolId === "translate" ? pipelineProgress.srt : null);

   // Los archivos que recibió el job, en su orden: los que el paso no tuvo que rehacer ("ya
   // estaba") no se le pasan a la tool, así que tampoco cuentan para los índices de sus eventos.
   const jobInputs = $derived((step.items ?? []).filter((it) => it.state !== "existed").map((it) => it.input));

   // Peso y duración de cada archivo, como en la vista de la tool (mientras llegan, solo el nombre).
   let infoByPath = $state({});
   $effect(() => {
      for (const path of jobInputs) {
         if (untrack(() => path in infoByPath)) continue;
         infoByPath[path] = null;
         Promise.resolve(bridge.get_file_info(path))
            .then((info) => {
               if (info && !info.error) infoByPath[path] = info;
            })
            .catch(() => {});
      }
   });

   const fileInfos = $derived(
      jobInputs.map((path) => ({
         name: basename(path),
         size_mb: 0,
         duration_seconds: null,
         ...(infoByPath[path] ?? {}),
         path,
      })),
   );
</script>

<Modal {onClose} size="5xl" height="fixed-85" labelledby="step-progress-title" class="gap-5">
   <div class="flex shrink-0 items-center justify-between gap-3">
      <h2 id="step-progress-title" class="min-w-0 truncate text-sm font-semibold text-white/80">{label}</h2>
      <div class="flex items-center gap-2">
         {#if srt}
            <button
               type="button"
               class="rounded-md border border-white/10 bg-white/5 px-2.5 py-1 text-xs text-white/40 hover:text-white/70"
               onclick={() => (viewer.showPromptModal = true)}
               title="Ver el prompt completo"
            >
               Prompt
            </button>
         {/if}
         <button
            type="button"
            class="rounded-md border border-white/10 bg-white/5 px-2.5 py-1 text-xs text-white/40 hover:text-white/70"
            onclick={() => (showLogs = true)}
         >
            Logs
         </button>
         <button type="button" class="px-2 py-1 text-xs text-white/30 hover:text-white" aria-label="Cerrar" onclick={onClose}>✕</button>
      </div>
   </div>

   <div class="flex min-h-0 flex-1 flex-col gap-5">
      {#if srt}
         <TranslateProgressPanel run={srt} {viewer} {fileInfos} />
      {:else}
         <FileProgressPanel {fileInfos} enableFileLogs={toolId === "transcribe"} />
      {/if}
   </div>
</Modal>

{#if showLogs}
   <LogsModal logs={progress.logs} onClose={() => (showLogs = false)} />
{/if}
