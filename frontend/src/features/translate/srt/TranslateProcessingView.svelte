<script>
   /**
    * TranslateProcessingView.svelte
    * ───────────────────────────────
    * Progreso en vivo de una corrida de Translate SRT: checklist de pasos (work info, título,
    * traducción), progreso por líneas y por archivo, y tres modales de detalle (stream de un
    * archivo, stream de todos y prompt completo).
    *
    * El estado que alimentan los eventos vive en useSrtProgress; el que comparten los modales,
    * en StreamViewer; cada modal, en su componente (StreamModal, SystemPromptModal). El cuerpo
    * (checklist, pestañas, archivos y modales) está en TranslateProgressPanel, que también usa
    * el Pipeline; acá quedan el encabezado, la salida con confirmación y los botones finales.
    */
   import { bridge } from "@shared/services/bridge.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";

   import LogsModal from "@shared/components/LogsModal.svelte";
   import Spinner from "@shared/ui/Spinner.svelte";
   import ConfirmModal from "@shared/ui/ConfirmModal.svelte";
   import TranslateProgressPanel from "@translate/srt/TranslateProgressPanel.svelte";
   import { useSrtProgress } from "@translate/srt/useSrtProgress.svelte.js";
   import { StreamViewer } from "@translate/srt/streamViewer.svelte.js";

   let { goHome, fileInfos = [], outputPath = "", onCancel, onBack } = $props();

   const run = useSrtProgress({ onCancel: () => onCancel?.() });
   const viewer = new StreamViewer();

   const finished = $derived(!progress.running && progress.success !== null);
   let showLogs = $state(false);

   // "← Translate" con una traducción en curso: antes volvía al menú sin cancelar el job, que
   // seguía corriendo en el backend sin que nadie lo viera. Ahora avisa primero.
   let showLeaveConfirm = $state(false);

   function requestGoHome() {
      if (progress.running) {
         showLeaveConfirm = true;
      } else {
         goHome();
      }
   }

   function confirmLeave() {
      showLeaveConfirm = false;
      onCancel?.();
      goHome();
   }
</script>

{#if showLeaveConfirm}
   <ConfirmModal
      title="Hay una traducción en curso"
      message="Si vuelves al menú de Translate ahora, se cancela. ¿Seguro que quieres salir?"
      confirmLabel="Cancelar y volver a Translate"
      cancelLabel="Seguir traduciendo"
      danger
      onConfirm={confirmLeave}
      onCancel={() => (showLeaveConfirm = false)}
   />
{/if}

{#if showLogs}
   <LogsModal logs={progress.logs} onClose={() => (showLogs = false)} />
{/if}

<div class="flex h-full flex-col">
   <!-- Header -->
   <header class="flex items-center border-b border-white/5 px-8 py-5 shrink-0">
      <button class="text-white/30 hover:text-white transition-colors text-sm" onclick={requestGoHome}> ← Translate </button>
      <span class="text-white/10 mx-3">/</span>
      <h1 class="text-sm font-semibold flex-1">Translate</h1>

      <div class="flex items-center gap-2">
         {#if progress.running}
            <Spinner size={14} duration="1.5s" />
            <button
               class="rounded-md border border-red-500/20 bg-red-500/10 px-2.5 py-1
                 text-xs text-red-400 hover:bg-red-500/20 transition-colors disabled:opacity-40"
               onclick={run.cancel}
               disabled={run.cancelling}
            >
               {run.cancelling ? "Deteniendo..." : "Cancelar"}
            </button>
         {/if}
         <button
            class="rounded-md border border-white/10 bg-white/5 px-2.5 py-1
               text-xs text-white/40 hover:text-white/70 transition-colors"
            onclick={() => (viewer.showPromptModal = true)}
            title="Ver el prompt completo"
         >
            Prompt
         </button>
         <button
            class="rounded-md border border-white/10 bg-white/5 px-2.5 py-1
               text-xs text-white/40 hover:text-white/70 transition-colors"
            onclick={() => (showLogs = !showLogs)}
         >
            Logs
         </button>
      </div>
   </header>

   <main class="flex flex-1 flex-col gap-5 overflow-hidden px-8 py-6">
      <TranslateProgressPanel {run} {viewer} {fileInfos} />

      <!-- Botones resultado -->
      {#if finished}
         <div class="shrink-0 flex items-center justify-center gap-2 pt-3 border-t border-white/5">
            {#if progress.success === true}
               <button
                  class="rounded-lg border border-white/10 bg-white/5 px-4 py-2
                   text-xs text-white/60 hover:text-white transition-colors"
                  onclick={() => bridge.open_folder(outputPath)}
               >
                  Abrir carpeta
               </button>
            {/if}
            <button
               class="rounded-lg border border-white/10 bg-white/5 px-4 py-2
                 text-xs text-white/60 hover:text-white transition-colors"
               onclick={onBack}
            >
               Volver
            </button>
         </div>
      {/if}
   </main>
</div>
