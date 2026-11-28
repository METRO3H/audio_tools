<script>
   /**
    * PipelineRunView.svelte
    * ───────────────────────
    * El estado de una ejecución: cada paso con su estado, mensaje y tiempo, el avance del paso en
    * curso (los eventos audiotools:* de su job) con su progreso detallado en un modal (el mismo
    * cuerpo que la vista de la tool), una matriz archivo × paso, el aviso de cada fallo (con
    * Reintentar, que retoma desde el primer paso no terminado) y Cancelar. El tiempo total es la
    * suma de los pasos: al reanudar no cuenta la espera entre una corrida y otra.
    *
    * Resultados: al terminar, "Ver videos" (la carpeta de lo que produjo el último paso con salidas)
    * y "Abrir carpeta base"; cada paso terminado con salidas tiene "Abrir carpeta"; y en la matriz,
    * un archivo hecho (✓ o =) se abre con un clic.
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
   import StepProgressModal from "./StepProgressModal.svelte";
   import RenameApprovalPanel from "./RenameApprovalPanel.svelte";
   import { pipelineState } from "./pipelineState.svelte.js";
   import {
      RUN_STATE_LABELS,
      STEP_STATE_LABELS,
      TOOL_ICONS,
      formatRunTime,
      runSeconds,
      stepSeconds,
   } from "./pipelineTools.js";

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

   // ── Resultados ──────────────────────────────────────────────────────────────
   // open_folder abre el Explorador con ese archivo seleccionado; open_file abre el archivo (o la
   // carpeta, si es una carpeta) con la aplicación del sistema.
   const RESULT_LABEL = { video: "Ver videos", subtitle: "Ver subtítulos", image: "Ver imágenes", audio: "Ver audios" };
   const OPENABLE = new Set(["ok", "existed"]);
   const outputsOf = (step) => step.outputs ?? [];
   const resultIndex = $derived(
      current ? current.steps.findLastIndex((s) => outputsOf(s).length > 0) : -1,
   );
   const resultLabel = $derived(
      resultIndex >= 0 ? (RESULT_LABEL[tools[template.steps[resultIndex]?.tool]?.output?.kind] ?? "Ver resultado") : "",
   );
   const openStepFolder = (step) => bridge.open_folder(outputsOf(step)[0].path);

   $effect(() => {
      if (!isLive) cancelling = false;
   });

   // ── Tiempos ─────────────────────────────────────────────────────────────────
   // Mientras corre, el reloj avanza cada segundo; al terminar quedan los tiempos del runner.
   let nowMs = $state(Date.now());
   $effect(() => {
      if (!isLive) return;
      nowMs = Date.now();
      const interval = setInterval(() => (nowMs = Date.now()), 1000);
      return () => clearInterval(interval);
   });
   const elapsedOf = (step) => stepSeconds(step, nowMs / 1000);
   const totalSeconds = $derived(runSeconds(current, nowMs / 1000));

   // ── Progreso detallado ──────────────────────────────────────────────────────
   // Solo del job que sigue el store `progress` (el del paso en curso, o el último si ya terminó):
   // si empieza otro paso, el modal se cierra solo. Se recuerda el job (no el paso): al reintentar,
   // el mismo paso corre con otro job_id y el modal no debe reabrirse solo.
   let detailJobId = $state(null);
   const hasDetail = (step) => !!step.job_id && current === pipelineState.run && progress.jobId === step.job_id;
   // Traducir nombres no tiene lista de archivos que seguir: solo barra y logs.
   const detailable = (i) => template.steps[i]?.tool !== "translate_filenames";
   const detailIndex = $derived(detailJobId ? (current?.steps.findIndex((s) => s.job_id === detailJobId) ?? -1) : -1);
   const detailStep = $derived(detailIndex >= 0 && hasDetail(current.steps[detailIndex]) ? current.steps[detailIndex] : null);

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
      awaiting: "text-indigo-300",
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
                  {#if totalSeconds != null}
                     <span class="text-xs tabular-nums text-white/40" title="Tiempo total de los pasos">· {formatRunTime(totalSeconds)}</span>
                  {/if}
                  <span class="text-xs text-white/30">· {current.base_folder}</span>
               </span>
               <div class="flex gap-2">
                  {#if isLive}
                     <button type="button" class="rounded-lg border border-red-500/30 px-3 py-1.5 text-xs text-red-300 hover:bg-red-500/10 disabled:opacity-40"
                        disabled={cancelling} onclick={cancel}>{cancelling ? "Cancelando..." : "Cancelar pipeline"}</button>
                  {/if}
                  {#if !isLive}
                     {#if resultIndex >= 0}
                        <button type="button"
                           class="rounded-lg px-3 py-1.5 text-xs font-medium {canRetry
                              ? 'border border-white/10 text-white/70 hover:text-white'
                              : 'bg-indigo-600 text-white hover:bg-indigo-500'}"
                           onclick={() => openStepFolder(current.steps[resultIndex])}>{resultLabel}</button>
                     {/if}
                     <button type="button" class="rounded-lg border border-white/10 px-3 py-1.5 text-xs text-white/70 hover:text-white"
                        onclick={() => bridge.open_file(current.base_folder)}>Abrir carpeta base</button>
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
                  {@const elapsed = elapsedOf(step)}
                  {@const canOpen = step.state !== "running" && outputsOf(step).length > 0}
                  <li class="flex flex-col gap-1.5 rounded-lg border border-white/10 bg-white/5 px-4 py-3">
                     <div class="flex items-center justify-between gap-3">
                        <span class="min-w-0 truncate text-sm text-white/80">
                           <span aria-hidden="true">{TOOL_ICONS[template.steps[i]?.tool]}</span> {stepLabel(step, i)}
                        </span>
                        <span class="shrink-0 text-xs {STATE_CLASS[step.state]}">
                           {STEP_STATE_LABELS[step.state] ?? step.state}{step.items?.length ? ` · ${done}/${step.items.length}` : ""}
                           {#if elapsed != null}<span class="tabular-nums text-white/40" title="Tiempo del paso">· {formatRunTime(elapsed)}</span>{/if}
                        </span>
                     </div>
                     {#if step.message}<span class="break-words text-xs text-white/40">{step.message}</span>{/if}
                     {#if step.state === "running" && step.job_id && progress.jobId === step.job_id}
                        <ProgressBar value={progress.value} running={progress.running} />
                     {/if}
                     {#if step.state === "awaiting" && isLive}
                        {#key `${step.job_id}`}
                           <RenameApprovalPanel runId={current.run_id} {step} />
                        {/key}
                     {/if}
                     {#if hasDetail(step) || canOpen}
                        <div class="flex justify-end gap-4">
                           {#if canOpen}
                              <button type="button" class="text-xs text-white/50 hover:text-white"
                                 aria-label="Abrir carpeta: {stepLabel(step, i)}" onclick={() => openStepFolder(step)}>Abrir carpeta</button>
                           {/if}
                           {#if hasDetail(step)}
                              {#if detailable(i)}
                                 <button type="button" class="text-xs text-indigo-300 hover:text-indigo-200" onclick={() => (detailJobId = step.job_id)}>
                                    Ver progreso detallado
                                 </button>
                              {/if}
                              {#if step.state === "running"}
                                 <button type="button" class="text-xs text-white/40 hover:text-white" onclick={() => (showLogs = true)}>Ver logs</button>
                              {/if}
                           {/if}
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
                                       {#if item && OPENABLE.has(item.state) && item.output}
                                          <button type="button" class="rounded px-1 hover:bg-white/10"
                                             aria-label="Abrir {basename(item.output)}" onclick={() => bridge.open_file(item.output)}>{ITEM_ICON[item.state]}</button>
                                       {:else}
                                          {item ? ITEM_ICON[item.state] : "—"}
                                       {/if}
                                    </td>
                                 {/each}
                              </tr>
                           {/each}
                        </tbody>
                     </table>
                  </div>
                  <p class="text-xs text-white/25">✓ hecho · = ya estaba · ✕ no se completó · · pendiente · clic en ✓ o = para abrir el archivo</p>
               </section>
            {/if}
         </div>
      {/if}
   </main>
</div>

{#if showLogs}
   <LogsModal logs={progress.logs} onClose={() => (showLogs = false)} />
{/if}

{#if detailStep}
   <StepProgressModal
      step={detailStep}
      toolId={template.steps[detailIndex]?.tool}
      label={stepLabel(detailStep, detailIndex)}
      onClose={() => (detailJobId = null)}
   />
{/if}
