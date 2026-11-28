<script>
   /**
    * PipelineLaunch.svelte
    * ──────────────────────
    * Antes de ejecutar: la carpeta base, la vista previa del backend (qué toma cada fuente, cuántos
    * archivos llegan a cada paso, qué se omitirá por estar hecho, qué queda sin pareja), la selección
    * manual de archivos de cada fuente, la carpeta de cada fuente elegida a mano («Cambiar carpeta…»,
    * solo para esta ejecución) y los datos que cambian con cada obra (título, info).
    *
    * Props:
    *   template   la plantilla (forma del editor)
    *   tools      catálogo indexado por id
    *   goBack     volver a la lista
    *   onEdit     abrir el editor con esta plantilla
    *   onStarted  function(run_id) — la ejecución arrancó
    */

   import { bridge } from "@shared/services/bridge.svelte.js";
   import { appConfig } from "@shared/state/config.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";
   import { usePlan } from "@shared/state/usePlan.svelte.js";
   import { basename } from "@shared/utils.js";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import BaseFolderPicker from "@shared/components/BaseFolderPicker.svelte";
   import Field from "@shared/ui/Field.svelte";
   import Spinner from "@shared/ui/Spinner.svelte";
   import IssueList from "./IssueList.svelte";
   import PipelineGraph from "./PipelineGraph.svelte";
   import { pipelineState } from "./pipelineState.svelte.js";
   import { TOOL_ICONS, forSaving, needsRunParams, needsTitle, relativeFolder } from "./pipelineTools.js";

   let { template, tools, goBack, onEdit, onStarted } = $props();

   const caps = $derived({ transcription: appConfig.transcription, videoEncoding: appConfig.videoEncoding });
   const toRun = $derived(forSaving(template, caps));

   let rawTitle = $state("");
   let rawPublisherInfo = $state("");
   let overrides = $state({}); // { source_id: [rutas elegidas] } solo para las fuentes que se tocaron
   let found = $state({}); // { source_id: [todas las rutas que encontró la regla] }
   let folders = $state({}); // { source_id: carpeta relativa } elegida a mano, en lugar de la regla
   let folderErrors = $state({});
   // Fuentes cuya lista se está volviendo a leer (cambió la carpeta base o la de la fuente): mientras
   // tanto la vista previa anterior no vale para ellas y se muestra el spinner en su lugar.
   let loading = $state({});
   let startError = $state("");
   let starting = $state(false);

   function onBaseFolderPicked() {
      overrides = {};
      found = {};
      folders = {};
      folderErrors = {};
      loading = Object.fromEntries(template.sources.map((s) => [s.id, true]));
   }

   /** Otra carpeta para la fuente: la selección manual de archivos de la anterior ya no vale. */
   function setFolder(sourceId, folder) {
      const { [sourceId]: _o, ...restOverrides } = overrides;
      overrides = restOverrides;
      delete found[sourceId];
      loading[sourceId] = true;
      if (folder) folders = { ...folders, [sourceId]: folder };
      else {
         const { [sourceId]: _f, ...rest } = folders;
         folders = rest;
      }
   }

   async function pickFolder(sourceId) {
      folderErrors[sourceId] = "";
      const picked = await bridge.pick_folder(appConfig.baseFolder || null);
      if (!picked) return;
      const result = relativeFolder(appConfig.baseFolder, picked);
      if (result.error) folderErrors[sourceId] = result.error;
      else setFolder(sourceId, result.folder);
   }

   const previewState = usePlan(
      () =>
         appConfig.baseFolder
            ? { template: toRun, base: appConfig.baseFolder, overrides: $state.snapshot(overrides), folders: $state.snapshot(folders) }
            : null,
      (o) => bridge.preview_pipeline(o.template, o.base, o.overrides, o.folders),
   );
   const preview = $derived(previewState.value);
   const issues = $derived(preview?.issues ?? []);
   const hasErrors = $derived(issues.some((i) => i.level === "error") || !!previewState.error);

   // Lo que encontró cada fuente sin selección manual: es la lista con casillas.
   // Solo con una respuesta al día (no pending): una anterior traería los archivos de otra carpeta.
   $effect(() => {
      if (!preview || previewState.pending) return;
      for (const [id, src] of Object.entries(preview.sources)) {
         if (!(id in overrides)) found[id] = src.files;
      }
      loading = {};
   });
   // Sin vista previa (o un fallo), no hay nada que esperar.
   $effect(() => {
      if (!previewState.pending && (!preview || previewState.error)) loading = {};
   });

   const isLoading = (sourceId) => !!appConfig.baseFolder && (!!loading[sourceId] || (!preview && previewState.pending));

   function isChecked(sourceId, path) {
      return !(sourceId in overrides) || overrides[sourceId].includes(path);
   }

   function toggle(sourceId, path) {
      const all = found[sourceId] ?? [];
      const current = sourceId in overrides ? overrides[sourceId] : all;
      const next = current.includes(path) ? current.filter((p) => p !== path) : all.filter((p) => p === path || current.includes(p));
      if (next.length === all.length) {
         const { [sourceId]: _, ...rest } = overrides;
         overrides = rest;
      } else {
         overrides = { ...overrides, [sourceId]: next };
      }
   }

   const canRun = $derived(
      !!preview && !previewState.pending && !hasErrors && !pipelineState.running && !progress.running && !starting,
   );

   async function run() {
      if (!canRun) return;
      starting = true;
      startError = "";
      try {
         const result = await bridge.run_pipeline({
            template: toRun,
            base_folder: appConfig.baseFolder,
            run_params: needsRunParams(template) ? { raw_title: rawTitle, raw_publisher_info: rawPublisherInfo } : {},
            overrides: $state.snapshot(overrides),
            folders: $state.snapshot(folders),
         });
         if (result.error) startError = result.error;
         else onStarted(result.run_id);
      } catch (err) {
         startError = err instanceof Error ? err.message : String(err);
      } finally {
         starting = false;
      }
   }

   const inputClass =
      "w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white placeholder-white/20 outline-none transition-colors focus:border-indigo-500/50";
</script>

<div class="flex h-full flex-col">
   <ViewHeader title="Pipeline · {template.name}" goHome={goBack} backLabel="Pipeline" />

   <main class="flex-1 overflow-y-auto px-8 py-8">
      <div class="mx-auto flex max-w-3xl flex-col gap-6">
         <div class="flex items-center justify-between">
            <span class="text-xs text-white/40">Una ejecución trabaja sobre una sola carpeta base.</span>
            <button type="button" class="text-xs text-indigo-400 hover:text-indigo-300" onclick={onEdit}>Editar plantilla</button>
         </div>

         <BaseFolderPicker onPick={onBaseFolderPicked} />

         {#if needsRunParams(template)}
            <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
               {#if needsTitle(template)}
                  <Field label="Título de la obra" for="run-title" help="Lo usa Translate para el título y la work info (igual que en la tool).">
                     <input id="run-title" type="text" bind:value={rawTitle} class={inputClass} />
                  </Field>
               {/if}
               <Field label="Info del publisher (opcional)" for="run-publisher" help="Texto libre con datos de la obra para la work info (Translate y Traducir nombres).">
                  <input id="run-publisher" type="text" bind:value={rawPublisherInfo} class={inputClass} />
               </Field>
            </div>
         {/if}

         <!-- La estructura sale de la plantilla y se dibuja ya: la vista previa solo llena los datos.
              Así, cuando llega (o cambia la carpeta), no aparece de golpe un bloque que empuje todo. -->
         <section class="flex flex-col gap-2" aria-labelledby="launch-sources-title">
            <h2 id="launch-sources-title" class="text-xs font-medium text-white/40">Archivos de cada fuente</h2>
            {#each template.sources as source (source.id)}
               {@const src = preview?.sources[source.id]}
               {@const files = found[source.id] ?? []}
               <div class="flex flex-col gap-1.5 rounded-lg border border-white/10 bg-white/5 p-3">
                  <div class="flex items-center justify-between gap-3">
                     <span class="min-w-0 truncate text-xs text-white/70">
                        {source.label} <span class="text-white/30">{src ? `· ./${src.folder}` : ""}</span>
                        {#if folders[source.id]}<span class="text-indigo-300/70"> · elegida a mano</span>{/if}
                     </span>
                     <div class="flex shrink-0 gap-3 text-xs">
                        {#if folders[source.id]}
                           <button type="button" class="text-white/40 hover:text-white" aria-label="Volver a la carpeta de la regla: {source.label}"
                              onclick={() => setFolder(source.id, null)}>Usar la regla</button>
                        {/if}
                        <button type="button" class="text-indigo-400 hover:text-indigo-300 disabled:opacity-30" disabled={!appConfig.baseFolder}
                           aria-label="Cambiar la carpeta de {source.label}" onclick={() => pickFolder(source.id)}>Cambiar carpeta…</button>
                     </div>
                  </div>
                  {#if folderErrors[source.id]}<span role="alert" class="text-xs text-red-400">{folderErrors[source.id]}</span>{/if}
                  <!-- Alto fijo: la lista no crece al llegar los archivos (tiene su propio scroll). -->
                  <div class="h-24 overflow-y-auto">
                     {#if isLoading(source.id)}
                        <span class="flex items-center gap-2 text-xs text-white/40" role="status">
                           <Spinner size={14} /> Revisando…
                        </span>
                     {:else if files.length}
                        <ul class="flex flex-col gap-0.5">
                           {#each files as path (path)}
                              <li>
                                 <label class="flex items-center gap-2 text-xs text-white/60">
                                    <input type="checkbox" checked={isChecked(source.id, path)} onchange={() => toggle(source.id, path)} />
                                    <span class="truncate">{basename(path)}</span>
                                 </label>
                              </li>
                           {/each}
                        </ul>
                     {:else if !appConfig.baseFolder}
                        <span class="text-xs text-white/20">Elige una carpeta base.</span>
                     {:else if preview}
                        <span class="text-xs text-yellow-400">{src?.error ?? "Sin archivos"}</span>
                     {:else}
                        <span class="flex items-center gap-2 text-xs text-white/40" role="status">
                           <Spinner size={14} /> Revisando…
                        </span>
                     {/if}
                  </div>
               </div>
            {/each}
         </section>

         <section class="flex flex-col gap-2" aria-labelledby="launch-steps-title">
            <h2 id="launch-steps-title" class="text-xs font-medium text-white/40">Qué hará cada paso</h2>
            <ol class="flex flex-col gap-1">
               {#each template.steps as step, index (step.id)}
                  {@const info = preview?.steps[step.id]}
                  <li class="flex items-center justify-between gap-3 rounded-lg px-3 py-2 text-xs text-white/60 odd:bg-white/5">
                     <span class="min-w-0 truncate">
                        {index + 1}. <span aria-hidden="true">{TOOL_ICONS[step.tool]}</span> {step.label || tools[step.tool].label}
                     </span>
                     <span class="shrink-0 truncate text-white/40">
                        {#if !info}
                           —
                        {:else if info.empty}
                           sin archivos
                        {:else if step.tool === "translate_filenames"}
                           {info.to_translate == null
                              ? `${info.outputs ?? 0} archivo(s)`
                              : info.to_translate
                                ? `${info.to_translate} nombre(s) para traducir · los demás pasos usan los nombres nuevos`
                                : "los nombres ya están en inglés: se omitirá"}
                        {:else}
                           {`${info.outputs ?? 0} archivo(s)`}{info.will_skip ? ` · ${info.will_skip} ya hecho(s), se omitirán` : ""}{info.unmatched?.length
                              ? ` · ${info.unmatched.length} sin pareja`
                              : ""}
                        {/if}
                     </span>
                  </li>
               {/each}
            </ol>
            <PipelineGraph template={toRun} {tools} {issues} />
         </section>

         <!-- Línea reservada para el estado de la revisión. -->
         <span class="min-h-4 text-xs text-white/30">{previewState.pending ? "Revisando la carpeta…" : ""}</span>

         <button
            class="w-full rounded-lg bg-indigo-600 py-2.5 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-30"
            onclick={run}
            disabled={!canRun}
         >
            Ejecutar pipeline
         </button>

         <!-- Problemas y errores DEBAJO del botón: varían en cantidad y no deben moverlo. -->
         {#if startError}<span role="alert" class="text-xs text-red-400">{startError}</span>{/if}
         {#if preview || previewState.error}
            <IssueList {issues} error={previewState.error} template={toRun} />
         {/if}
      </div>
   </main>
</div>
