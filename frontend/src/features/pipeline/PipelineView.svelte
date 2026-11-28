<script>
   /**
    * PipelineView.svelte
    * ────────────────────
    * Tool "Pipeline": encadena tools existentes sobre una carpeta base. Pantallas:
    *   home    plantillas guardadas y ejecuciones recientes
    *   edit    editor de una plantilla (fuentes, pasos, conexiones, opciones)
    *   launch  carpeta base, vista previa y ejecutar
    *   run     estado de una ejecución (en curso o guardada)
    *
    * Si al abrir hay una ejecución en curso (la UI se recargó), va directo a "run".
    *
    * Props:
    *   goHome  function — volver al inicio
    */

   import { bridge } from "@shared/services/bridge.svelte.js";
   import Spinner from "@shared/ui/Spinner.svelte";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import PipelineHome from "./PipelineHome.svelte";
   import PipelineEditor from "./PipelineEditor.svelte";
   import PipelineLaunch from "./PipelineLaunch.svelte";
   import PipelineRunView from "./PipelineRunView.svelte";
   import { pipelineState } from "./pipelineState.svelte.js";
   import { forEditing } from "./pipelineTools.js";

   let { goHome } = $props();

   let screen = $state("loading"); // loading | home | edit | launch | run | error
   let catalog = $state(null);
   let loadError = $state("");
   let template = $state(null); // la plantilla que se edita o se ejecuta (forma del editor)
   let viewedRun = $state(null); // una ejecución guardada que se está mirando

   $effect(() => {
      (async () => {
         try {
            catalog = await bridge.get_pipeline_catalog();
            await pipelineState.reconnect();
            screen = pipelineState.running ? "run" : "home";
         } catch (err) {
            loadError = err instanceof Error ? err.message : String(err);
            screen = "error";
         }
      })();
   });

   const tools = $derived(Object.fromEntries((catalog?.tools ?? []).map((t) => [t.id, t])));

   function edit(t) {
      template = forEditing(t);
      screen = "edit";
   }

   function launch(t) {
      template = forEditing(t);
      screen = "launch";
   }

   async function openRun(runId) {
      const run = await bridge.get_pipeline_run(runId);
      if (!run) return;
      viewedRun = run;
      screen = "run";
   }

   function started() {
      viewedRun = null;
      screen = "run";
   }

   function backToHome() {
      viewedRun = null;
      screen = "home";
   }
</script>

{#if screen === "loading" || screen === "error"}
   <div class="flex h-full flex-col">
      <ViewHeader title="Pipeline" {goHome} />
      <main class="flex flex-1 items-center justify-center gap-2 text-xs text-white/30">
         {#if screen === "loading"}
            <Spinner size={14} /> Cargando...
         {:else}
            <span role="alert" class="text-red-400">No se pudo abrir el Pipeline: {loadError}</span>
         {/if}
      </main>
   </div>
{:else if screen === "home"}
   <PipelineHome {goHome} {catalog} onEdit={edit} onLaunch={launch} onOpenRun={openRun} />
{:else if screen === "edit"}
   <PipelineEditor {template} {tools} goBack={backToHome} onLaunch={launch} />
{:else if screen === "launch"}
   <PipelineLaunch {template} {tools} goBack={backToHome} onEdit={() => edit(template)} onStarted={started} />
{:else if screen === "run"}
   <PipelineRunView {tools} run={viewedRun} goBack={backToHome} />
{/if}
