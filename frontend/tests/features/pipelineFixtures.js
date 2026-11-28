// Fixtures compartidos por los tests del Pipeline. El catálogo (tools, puertos, plantilla de
// referencia) está en pipelineCatalog.json, que un test de pytest mantiene igual al del backend.
import catalog from "./pipelineCatalog.json";

export const VIDEO_CAPS = {
   encoders: [
      { id: "cpu", label: "CPU (libx264)" },
      { id: "nvidia", label: "NVIDIA (nvenc)" },
   ],
   encoder_priority: ["nvidia", "cpu"],
   presets: { cpu: ["fast", "medium", "slow"], nvidia: ["p1", "p4", "p6"] },
   default_presets: { cpu: "medium", nvidia: "p4" },
   fps: [1, 24, 30],
   resolutions: ["1280x720", "1920x1080"],
   quality_range: [0, 51],
};

export const CATALOG = catalog;
export const TOOLS = Object.fromEntries(catalog.tools.map((t) => [t.id, t]));

/** Un estado de ejecución como lo emite core/pipeline/runner.py. */
export function runSnapshot(overrides = {}) {
   const template = structuredClone(catalog.default_template);
   const steps = template.steps.map((s) => ({
      id: s.id, attempt: 0, state: "pending", message: "", items: [], outputs: [], job_id: null,
      started_at: null, finished_at: null, warning: null,
   }));
   return {
      run_id: "run-1",
      template,
      base_folder: "C:/Obra",
      run_params: {},
      sources: {},
      state: "running",
      created_at: 1,
      finished_at: null,
      current_step: null,
      steps,
      ...overrides,
   };
}
