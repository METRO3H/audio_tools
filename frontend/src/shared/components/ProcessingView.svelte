<script>
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import FileProgressPanel from "@shared/components/FileProgressPanel.svelte";
   import LogsModal from "@shared/components/LogsModal.svelte";
   import Spinner from "@shared/ui/Spinner.svelte";
   import { bridge } from "@shared/services/bridge.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";

   let {
      title,
      goHome,
      fileInfos = [],
      outputPath = null,
      onCancel,
      onBack,
      showOpenFile = true,
      enableFileLogs = false,
   } = $props();

   // ── Logs ────────────────────────────────────────────────────────────────────

   let showLogs = $state(false);

   // ── Cancelación ─────────────────────────────────────────────────────────────
   // Entre el clic en "Cancelar" y el `audiotools:done` puede pasar tiempo (p. ej. la
   // transcripción solo revisa la bandera entre segmentos): se muestra "Cancelando...".

   let cancelling = $state(false);

   async function handleCancel() {
      cancelling = true;
      try {
         await onCancel?.();
      } catch {
         cancelling = false; // el puente falló: se puede volver a intentar
      }
   }

   $effect(() => {
      if (!progress.running) cancelling = false;
   });

   // ── Estado final ────────────────────────────────────────────────────────────
   // El cuerpo (progreso, error/aviso y archivos) está en FileProgressPanel, que también usa el
   // modal de detalle del Pipeline.

   const finished = $derived(!progress.running && progress.success !== null);
</script>

{#if showLogs}
   <LogsModal logs={progress.logs} onClose={() => (showLogs = false)} />
{/if}

<div class="flex h-full flex-col">
   <!-- Header -->
   <header class="flex items-center border-b border-white/5 px-8 py-5 shrink-0">
      <button class="text-white/30 hover:text-white transition-colors text-sm" onclick={goHome}> ← Inicio </button>
      <span class="text-white/10 mx-3">/</span>
      <h1 class="text-sm font-semibold flex-1">{title}</h1>

      <div class="flex items-center gap-2">
         {#if progress.running}
            <Spinner size={14} duration="1.5s" />
            <button
               class="rounded-md border border-red-500/20 bg-red-500/10 px-2.5 py-1
                 text-xs text-red-400 hover:bg-red-500/20 transition-colors disabled:opacity-40"
               onclick={handleCancel}
               disabled={cancelling}
            >
               {cancelling ? "Cancelando..." : "Cancelar"}
            </button>
         {/if}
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
      <FileProgressPanel {fileInfos} {enableFileLogs} {cancelling} />

      <!-- Botones resultado -->
      {#if finished}
         <div
            class="shrink-0 flex items-center justify-center gap-2 pt-2
                  border-t border-white/5 bg-zinc-950"
         >
            {#if progress.success === true}
               <button
                  class="rounded-lg border border-white/10 bg-white/5 px-4 py-2
                   text-xs text-white/60 hover:text-white transition-colors"
                  onclick={() => bridge.open_folder(outputPath)}
               >
                  Abrir carpeta
               </button>
               {#if showOpenFile}
                  <button
                     class="rounded-lg border border-white/10 bg-white/5 px-4 py-2
                     text-xs text-white/60 hover:text-white transition-colors"
                     onclick={() => bridge.open_file(outputPath)}
                  >
                     Abrir archivo
                  </button>
               {/if}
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
