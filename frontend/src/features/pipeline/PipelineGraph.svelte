<script>
   /**
    * PipelineGraph.svelte
    * ─────────────────────
    * Mini-mapa de solo lectura de las conexiones: fuentes a la izquierda y cada paso en la columna
    * de su profundidad (1 + la del más profundo de los que lo alimentan). Un paso con errores se marca
    * en rojo; con `states` (la vista de ejecución) cada paso toma el color de su estado.
    *
    * Props:
    *   template  { sources, steps }
    *   tools     catálogo indexado por id
    *   issues    problemas de validación (opcional)
    *   states    { [step_id]: estado } (opcional)
    */

   import { STEP_STATE_LABELS } from "./pipelineTools.js";

   let { template, tools, issues = [], states = null } = $props();

   const COL_W = 170;
   const NODE_W = 140;
   const NODE_H = 30;
   const ROW_H = 44;

   const layout = $derived.by(() => {
      const depth = {};
      const nodes = [];
      for (const s of template.sources) {
         depth[`source:${s.id}`] = 0;
         nodes.push({ ref: `source:${s.id}`, label: s.label, kind: "source", id: s.id });
      }
      template.steps.forEach((s, i) => {
         const producers = Object.values(s.inputs).filter(Boolean);
         depth[`step:${s.id}`] = 1 + Math.max(0, ...producers.map((r) => depth[r] ?? 0));
         nodes.push({ ref: `step:${s.id}`, label: `${i + 1}. ${s.label || tools[s.tool]?.label || s.tool}`, kind: "step", id: s.id });
      });
      const rows = {};
      for (const n of nodes) {
         const d = depth[n.ref];
         rows[d] = (rows[d] ?? 0) + 1;
         n.x = d * COL_W + 4;
         n.y = (rows[d] - 1) * ROW_H + 4;
      }
      const at = Object.fromEntries(nodes.map((n) => [n.ref, n]));
      const edges = [];
      for (const s of template.steps) {
         for (const ref of Object.values(s.inputs)) {
            if (ref && at[ref]) edges.push({ from: at[ref], to: at[`step:${s.id}`] });
         }
      }
      const width = Math.max(...nodes.map((n) => n.x + NODE_W), 0) + 8;
      const height = Math.max(...nodes.map((n) => n.y + NODE_H), 0) + 8;
      return { nodes, edges, width, height };
   });

   const errorSteps = $derived(new Set(issues.filter((i) => i.level === "error" && i.step).map((i) => i.step)));

   const STATE_CLASS = {
      ok: "stroke-emerald-500/60",
      warning: "stroke-yellow-400/60",
      partial: "stroke-yellow-400/60",
      skipped: "stroke-white/30",
      failed: "stroke-red-500/70",
      blocked: "stroke-red-500/40",
      cancelled: "stroke-white/30",
      running: "stroke-indigo-400",
      pending: "stroke-white/15",
   };

   function nodeClass(n) {
      if (n.kind === "source") return "fill-white/5 stroke-sky-400/40";
      if (states) return `fill-white/5 ${STATE_CLASS[states[n.id]] ?? "stroke-white/15"}`;
      return errorSteps.has(n.id) ? "fill-red-500/10 stroke-red-500/50" : "fill-white/5 stroke-white/20";
   }

   const short = (text) => (text.length > 20 ? `${text.slice(0, 19)}…` : text);
</script>

<div class="overflow-x-auto rounded-lg border border-white/5 bg-black/10 p-2">
   <svg width={layout.width} height={layout.height} role="img" aria-label="Mapa de conexiones del pipeline">
      {#each layout.edges as e, i (i)}
         <path
            d="M {e.from.x + NODE_W} {e.from.y + NODE_H / 2} C {e.from.x + NODE_W + 20} {e.from.y + NODE_H / 2}, {e.to.x - 20} {e.to.y + NODE_H / 2}, {e.to.x} {e.to.y + NODE_H / 2}"
            class="fill-none stroke-white/20"
            stroke-width="1.5"
         />
      {/each}
      {#each layout.nodes as n (n.ref)}
         <g>
            <title>{n.label}{states && n.kind === "step" ? ` — ${STEP_STATE_LABELS[states[n.id]] ?? ""}` : ""}</title>
            <rect x={n.x} y={n.y} width={NODE_W} height={NODE_H} rx="6" class={nodeClass(n)} stroke-width="1.5" />
            <text x={n.x + 8} y={n.y + NODE_H / 2 + 4} class="fill-white/70 text-[11px]">{short(n.label)}</text>
         </g>
      {/each}
   </svg>
</div>
