/**
 * pipelineState.svelte.js
 * ────────────────────────
 * Estado global de la ejecución del Pipeline. Escucha los eventos del backend
 * (core/pipeline/runner.py):
 *   audiotools:pipeline:run    { run_id, run }   el estado completo, en cada cambio
 *   audiotools:pipeline:alert  { run_id, step_id, step_label, state, message }   un paso falló
 *
 * Además, mientras un paso corre, apunta el store `progress` a su job_id: así la barra, los logs y
 * el estado de ese paso salen de los mismos eventos audiotools:* de siempre.
 *
 *   pipelineState.run       // el último estado recibido (o null)
 *   pipelineState.running   // true mientras haya una ejecución en curso
 *   pipelineState.alerts    // [{ run_id, step_id, step_label, state, message }] sin descartar
 *   pipelineState.dismiss(index)   pipelineState.reset()
 *   await pipelineState.reconnect()  // pide al backend la ejecución en curso (si la UI se recargó)
 */

import { bridge } from "@shared/services/bridge.svelte.js";
import { progress } from "@shared/state/progress.svelte.js";

export const pipelineState = $state({
   run: null,
   alerts: [],

   get running() {
      return this.run?.state === "running";
   },

   dismiss(index) {
      this.alerts = this.alerts.filter((_, i) => i !== index);
   },

   reset() {
      this.run = null;
      this.alerts = [];
   },

   async reconnect() {
      try {
         const run = await bridge.get_active_pipeline_run();
         if (run) applyRun(run);
      } catch {
         // sin backend (o sin ejecución): nada que reconectar
      }
   },
});

/** El job_id del paso que está corriendo, o null. */
export function currentJobId(run) {
   if (!run || run.state !== "running") return null;
   const step = run.steps.find((s) => s.id === run.current_step);
   return step?.state === "running" ? (step.job_id ?? null) : null;
}

function applyRun(run) {
   if (pipelineState.run && pipelineState.run.run_id !== run.run_id) pipelineState.alerts = [];
   pipelineState.run = run;
   const jobId = currentJobId(run);
   if (jobId && progress.jobId !== jobId) {
      progress.reset();
      progress.jobId = jobId;
      progress.running = true;
   }
}

if (typeof window !== "undefined") {
   window.addEventListener("audiotools:pipeline:run", (/** @type {CustomEvent} */ e) => {
      if (e.detail?.run) applyRun(e.detail.run);
   });

   window.addEventListener("audiotools:pipeline:alert", (/** @type {CustomEvent} */ e) => {
      if (!e.detail) return;
      if (pipelineState.run && e.detail.run_id !== pipelineState.run.run_id) return;
      pipelineState.alerts = [...pipelineState.alerts, e.detail];
   });
}
