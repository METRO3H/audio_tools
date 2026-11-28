<script>
   /**
    * OptimizeImageView.svelte
    * ─────────────────────────
    * Tool "Optimizar imagen": deja cada imagen por debajo de un peso máximo. Las grandes producen
    * '<nombre>_opt.jpg' junto al original (que no se toca); las que ya cumplen se usan tal cual.
    * Es la misma optimización que Audio→Video aplica a su imagen de fondo.
    *
    * Props:
    *   goHome  function — volver al inicio
    */

   import { bridge } from "@shared/services/bridge.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";
   import { appConfig } from "@shared/state/config.svelte.js";
   import { useToolRun } from "@shared/state/useToolRun.svelte.js";
   import { persisted } from "@shared/state/persisted.svelte.js";
   import { usePlan } from "@shared/state/usePlan.svelte.js";
   import { useFileSelection } from "@shared/state/useFileSelection.svelte.js";
   import ProcessingView from "@shared/components/ProcessingView.svelte";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import FileList from "@shared/components/FileList.svelte";
   import BaseFolderPicker from "@shared/components/BaseFolderPicker.svelte";
   import OptimizeImageFields from "./OptimizeImageFields.svelte";
   import { OPTIMIZE_DEFAULT_CFG, isValidMaxKb } from "./optimizeImageOptions.js";

   let { goHome } = $props();

   const job = useToolRun("run_optimize_image");

   const IMAGE_PATTERNS = ["*.jpg", "*.jpeg", "*.png", "*.webp"];

   // ── Estado ──────────────────────────────────────────────────────────────────

   const cfg = persisted("optimize_image_config", { ...OPTIMIZE_DEFAULT_CFG });

   const selection = useFileSelection({
      scan: (folder) => bridge.scan_images(folder),
      pick: () => bridge.pick_files(IMAGE_PATTERNS, appConfig.baseFolder, "image"),
      emptyHint: "No se encontraron imágenes en ./images",
      formatDetected: (n) => `✓ ${n} imagen(es) detectadas`,
   });

   const fileInfos = $derived(selection.files);

   // ── Plan ─────────────────────────────────────────────────────────────────────

   const maxKbValid = $derived(isValidMaxKb(cfg.maxKb));

   const planOptions = $derived.by(() => {
      if (!fileInfos.length || !maxKbValid) return null;
      return { file_paths: fileInfos.map((f) => f.path), max_kb: cfg.maxKb };
   });

   // plan = { max_bytes, to_optimize, files: [{ name, path, size_bytes, action, output, output_name, exists }] }
   const planState = usePlan(() => planOptions, (options) => bridge.plan_optimize_image(options));
   const plan = $derived(planState.value);
   const planError = $derived(planState.error);
   const planPending = $derived(planState.pending);

   const counts = $derived.by(() => {
      const files = plan?.files ?? [];
      const count = (action) => files.filter((f) => f.action === action).length;
      return { optimize: count("optimize"), reuse: count("reuse"), skip: count("skip") };
   });

   const overwritten = $derived((plan?.files ?? []).filter((f) => f.exists).map((f) => f.output_name));

   const summary = $derived.by(() => {
      if (!plan) return "";
      const parts = [];
      if (counts.optimize) parts.push(`${counts.optimize} se optimizará(n)`);
      if (counts.reuse) parts.push(`${counts.reuse} ya tiene(n) versión optimizada`);
      if (counts.skip) parts.push(`${counts.skip} ya cumple(n) el límite`);
      return parts.join(" · ");
   });

   // Filas de ProcessingView: todas las imágenes del plan, en orden.
   const processingFiles = $derived.by(() => {
      const sizeByPath = new Map(fileInfos.map((f) => [f.path, f.size_mb]));
      return (plan?.files ?? []).map((f) => ({
         name: f.name,
         size_mb: sizeByPath.get(f.path) ?? 0,
         duration_seconds: 0,
         path: f.path,
      }));
   });

   const firstOutput = $derived((plan?.files ?? []).find((f) => f.action !== "skip")?.output ?? "");

   // ── Validación ───────────────────────────────────────────────────────────────

   // Sin nada que optimizar no hay nada que ejecutar. Tampoco mientras haya un plan en vuelo.
   const canRun = $derived(!!plan && counts.optimize > 0 && !planPending && !progress.running);

   async function run() {
      if (!canRun) return;
      await job.start(planOptions);
   }
</script>

{#if job.processing}
   <ProcessingView
      title="Optimizar imagen"
      {goHome}
      fileInfos={processingFiles}
      outputPath={firstOutput}
      onCancel={job.cancel}
      onBack={job.back}
   />
{:else}
   <div class="flex h-full flex-col">
      <ViewHeader title="Optimizar imagen" {goHome} />

      <main class="flex flex-1 flex-col items-center overflow-y-auto px-8 py-10">
         <div class="flex w-full max-w-lg flex-col gap-5">
            <BaseFolderPicker onPick={(folder) => selection.loadFromFolder(folder)} />

            <FileList
               label="Imágenes"
               fileInfos={selection.files}
               autoHint={selection.hint}
               loading={selection.loading}
               height="fixed"
               onPickFiles={selection.pickFiles}
               onRemove={selection.remove}
               emptyText={appConfig.baseFolder ? "No se encontraron imágenes en ./images" : "Selecciona una carpeta base primero"}
            />

            <div class="flex flex-col gap-1.5 border-t border-white/5 pt-4">
               <OptimizeImageFields values={cfg} />
            </div>

            <!-- Línea reservada aunque no haya plan todavía: así no empuja el botón al llegar. -->
            <span class="min-h-4 text-xs text-white/30" data-testid="optimize-summary">{summary}</span>

            <button
               class="w-full rounded-lg bg-indigo-600 py-2.5 text-sm font-medium
                 text-white transition-colors hover:bg-indigo-500
                 disabled:opacity-30 disabled:cursor-not-allowed"
               onclick={run}
               disabled={!canRun}
            >
               Optimizar imágenes
            </button>

            <!-- Lo que llega con el plan va DEBAJO del botón: así, al aparecer, no mueve nada de arriba. -->
            {#if overwritten.length}
               <span class="text-xs text-yellow-400">Se sobrescribirá: {overwritten.join(", ")}</span>
            {/if}
            {#if plan && counts.optimize === 0}
               <span class="text-xs text-emerald-400">No hay nada que optimizar.</span>
            {/if}
            {#if planError}
               <span role="alert" class="text-xs text-red-400 break-words">{planError}</span>
            {/if}
         </div>
      </main>
   </div>
{/if}
