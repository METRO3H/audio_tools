<script>
   /**
    * PipelineRunView.svelte
    * ───────────────────────
    * El estado de una ejecución: cada paso con su estado y mensaje, el avance del paso en curso (los
    * eventos audiotools:* de su job), una matriz archivo × paso, el aviso de cada fallo (con
    * Reintentar, que retoma desde el primer paso no terminado) y Cancelar.
    *
    * Props:
    *   tools   catálogo indexado por id
    *   run     una ejecución guardada a mirar; null = la que está en curso (pipelineState)
    *   goBack  volver a la lista
    */

   import { bridge } from "@shared/services/bridge.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";
   import { basename } from "@shared/utils.js";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import LogsModal from "@shared/components/LogsModal.svelte";
   import ProgressBar from "@shared/ui/ProgressBar.svelte";
   import Spinner from "@shared/ui/Spinner.svelte";
   import PipelineGraph from "./PipelineGraph.svelte";
   import { pipelineState } from "./pipelineState.svelte.js";
   import { RUN_STATE_LABELS, STEP_STATE_LABELS, TOOL_ICONS } from "./pipelineTools.js";

   let { tools, run = null, goBack } = $props();

   let showLogs = $state(false);
   let actionError = $state("");
   let cancelling = $state(false);

   // La ejecución en vivo gana si es la misma (o si no se pidió mirar otra).
   const current = $derived(
      !run || (pipelineState.run && pipelineState.run.run_id === run.run_id) ? pipelineState.run : run,
   );
   const isLive = $derived(!!current && current.state === "running");
   const template = $derived(current?.template);
   const states = $derived(Object.fromEntries((current?.steps ?? []).map((s) => [s.id, s.state])));
   const alerts = $derived(
      pipelineState.alerts.map((a, i) => ({ ...a, index: i })).filter((a) => a.run_id === current?.run_id),
   );
   const canRetry = $derived(!!current && !isLive && ["failed", "partial", "cancelled"].includes(current.state));

   $effect(() => {
      if (!isLive) cancelling = false;
   });

   // Matriz archivo × paso: las keys de todos los pasos, en orden de aparición.
   const matrix = $derived.by(() => {
      if (!current) return { keys: [], cell: () => null };
      const keys = [];
      const byStep = {};
      for (const step of current.steps) {
         byStep[step.id] = {};
         for (const item of step.items ?? []) {
            if (!keys.includes(item.key)) keys.push(item.key);
            byStep[step.id][item.key] = item;
         }
      }
      return { keys, cell: (stepId, key) => byStep[stepId]?.[key] ?? null };
   });

   const ITEM_ICON = { ok: "✓", existed: "=", failed: "✕", pending: "·" };
   const ITEM_CLASS = { ok: "text-emerald-400", existed: "text-white/40", failed: "text-red-400", pending: "text-white/20" };
   const ITEM_TITLE = { ok: "Hecho", existed: "Ya estaba hecho", failed: "No se completó", pending: "Pendiente" };

   const STATE_CLASS = {
      ok: "text-emerald-400",
      warning: "text-yellow-400",
      partial: "text-yellow-400",
      skipped: "text-white/40",
      failed: "text-red-400",
      blocked: "text-red-400/70",
      cancelled: "text-white/40",
      running: "text-indigo-300",
      pending: "text-white/30",
   };

   async function cancel() {
      cancelling = true;
      await bridge.cancel_pipeline();
   }

   async function retry() {
      actionError = "";
      const result = await bridge.resume_pipeline(current.run_id);
      if (result?.error) {
         actionError = result.error;
         return;
      }
      pipelineState.alerts = pipelineState.alerts.filter((a) => a.run_id !== current.run_id);
   }

   const stepLabel = (step, i) => `${i + 1}. ${template.steps[i]?.label || tools[template.steps[i]?.tool]?.label || step.id}`;
</script>

<div class="flex h-full flex-col">
   <ViewHeader title="Pipeline · {template?.name ?? 'ejecución'}" goHome={goBack} backLabel="Pipeline" />

   <main class="flex-1 overflow-y-auto px-8 py-8">
      {#if !current}
         <p class="text-center text-xs text-white/30">No hay ninguna ejecución para mostrar.</p>
      {:else}
         <div class="mx-auto flex max-w-3xl flex-col gap-6">
            <div class="flex flex-wrap items-center justify-between gap-3">
               <span class="flex items-center gap-2 text-sm {STATE_CLASS[current.state] ?? 'text-white/60'}">
                  {#if isLive}<Spinner size={14} />{/if}
                  {RUN_STATE_LABELS[current.state] ?? current.state}
                  <span class="text-xs text-white/30">· {current.base_folder}</span>
               </span>
               <div class="flex gap-2">
                  {#if isLive}
                     <button type="button" class="rounded-lg border border-red-500/30 px-3 py-1.5 text-xs text-red-300 hover:bg-red-500/10 disabled:opacity-40"
                        disabled={cancelling} onclick={cancel}>{cancelling ? "Cancelando..." : "Cancelar pipeline"}</button>
                  {/if}
                  {#if canRetry}
                     <button type="button" class="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500" onclick={retry}>
                        Reintentar desde el primer paso sin terminar
                     </button>
                  {/if}
               </div>
            </div>

            {#each alerts as alert (alert.index)}
               <div role="alert" class="flex items-start justify-between gap-3 rounded-lg border border-red-500/30 bg-red-500/10 px-4 py-3">
                  <div class="flex min-w-0 flex-col gap-1">
                     <span class="text-sm text-red-200">
                        {alert.step_label}: {STEP_STATE_LABELS[alert.state] ?? alert.state}
                     </span>
                     <span class="break-words text-xs text-red-200/70">{alert.message}</span>
                     {#if isLive}<span class="text-xs text-white/40">Los pasos que no dependen de este siguen corriendo; podrás reintentar al terminar.</span>{/if}
                  </div>
                  <button type="button" class="shrink-0 text-xs text-white/40 hover:text-white" aria-label="Descartar aviso"
                     onclick={() => pipelineState.dismiss(alert.index)}>✕</button>
               </div>
            {/each}
            {#if actionError}<span role="alert" class="text-xs text-red-400">{actionError}</span>{/if}

            <!-- Pasos -->
            <ol class="flex flex-col gap-2" aria-label="Pasos">
               {#each current.steps as step, i (step.id)}
                  {@const done = (step.items ?? []).filter((it) => it.state === "ok" || it.state === "existed").length}
                  <li class="flex flex-col gap-1.5 rounded-lg border border-white/10 bg-white/5 px-4 py-3">
                     <div class="flex items-center justify-between gap-3">
                        <span class="min-w-0 truncate text-sm text-white/80">
                           <span aria-hidden="true">{TOOL_ICONS[template.steps[i]?.tool]}</span> {stepLabel(step, i)}
                        </span>
                        <span class="shrink-0 text-xs {STATE_CLASS[step.state]}">
                           {STEP_STATE_LABELS[step.state] ?? step.state}{step.items?.length ? ` · ${done}/${step.items.length}` : ""}
                        </span>
                     </div>
                     {#if step.message}<span class="break-words text-xs text-white/40">{step.message}</span>{/if}
                     {#if step.state === "running" && step.job_id && progress.jobId === step.job_id}
                        <ProgressBar value={progress.value} running={progress.running} />
                        <div class="flex justify-end">
                           <button type="button" class="text-xs text-white/40 hover:text-white" onclick={() => (showLogs = true)}>Ver logs</button>
                        </div>
                     {/if}
                  </li>
               {/each}
            </ol>

            <PipelineGraph {template} {tools} {states} />

            {#if matrix.keys.length}
               <section class="flex flex-col gap-2" aria-labelledby="run-matrix-title">
                  <h2 id="run-matrix-title" class="text-xs font-medium text-white/40">Archivo por paso</h2>
                  <div class="overflow-x-auto rounded-lg border border-white/5">
                     <table class="w-full text-xs">
                        <thead>
                           <tr class="text-white/40">
                              <th scope="col" class="px-3 py-2 text-left font-normal">Archivo</th>
                              {#each current.steps as step, i (step.id)}
                                 <th scope="col" class="px-2 py-2 font-normal" title={stepLabel(step, i)}>{i + 1}</th>
                              {/each}
                           </tr>
                        </thead>
                        <tbody>
                           {#each matrix.keys as key (key)}
                              <tr class="odd:bg-white/5">
                                 <th scope="row" class="max-w-48 truncate px-3 py-1.5 text-left font-normal text-white/60">{key}</th>
                                 {#each current.steps as step (step.id)}
                                    {@const item = matrix.cell(step.id, key)}
                                    <td class="px-2 py-1.5 text-center {item ? ITEM_CLASS[item.state] : 'text-white/10'}"
                                       title={item ? `${ITEM_TITLE[item.state]}: ${basename(item.output)}` : "No pasa por este paso"}>
                                       {item ? ITEM_ICON[item.state] : "—"}
                                    </td>
                                 {/each}
                              </tr>
                           {/each}
                        </tbody>
                     </table>
                  </div>
                  <p class="text-xs text-white/25">✓ hecho · = ya estaba · ✕ no se completó · · pendiente</p>
               </section>
            {/if}
         </div>
      {/if}
   </main>
</div>

{#if showLogs}
   <LogsModal logs={progress.logs} onClose={() => (showLogs = false)} />
{/if}
