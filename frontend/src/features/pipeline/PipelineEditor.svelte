<script>
   /**
    * PipelineEditor.svelte
    * ──────────────────────
    * Editor de una plantilla: nombre, fuentes (de dónde salen los archivos), pasos en orden de
    * ejecución con sus conexiones, dónde corre cada uno, qué hacer con lo ya hecho y sus opciones (los
    * mismos formularios que la tool). La validación del backend se pide en vivo y marca cada paso.
    *
    * Fuentes y Pasos van en pestañas; el mapa de conexiones queda fijo arriba y un clic en un nodo
    * lleva a esa fuente o paso. Las fuentes de subtítulos se eligen de un desplegable (por defecto
    * transcriptions/english) o con "Otra carpeta…" (a mano o con Elegir…).
    *
    * Props:
    *   template  la plantilla (forma del editor: ver pipelineTools.forEditing)
    *   tools     catálogo del backend indexado por id
    *   goBack    volver a la lista
    *   onLaunch  function(template) — ir a ejecutarla (después de guardarla)
    */

   import { tick, untrack } from "svelte";
   import { bridge } from "@shared/services/bridge.svelte.js";
   import { appConfig } from "@shared/state/config.svelte.js";
   import { usePlan } from "@shared/state/usePlan.svelte.js";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import Field from "@shared/ui/Field.svelte";
   import Select from "@shared/ui/Select.svelte";
   import SegmentedControl from "@shared/ui/SegmentedControl.svelte";
   import StepOptionsModal from "./StepOptionsModal.svelte";
   import PipelineGraph from "./PipelineGraph.svelte";
   import IssueList from "./IssueList.svelte";
   import {
      KIND_LABELS,
      CUSTOM_FOLDER,
      KIND_ICONS,
      SOURCE_RULES,
      SUBTITLE_FOLDERS,
      TOOL_ICONS,
      FIRST_ONLY_TOOLS,
      forSaving,
      insertStep,
      moveStep,
      newSource,
      newStep,
      producersFor,
      relativeFolder,
      removeNode,
      summarize,
   } from "./pipelineTools.js";

   let { template, tools, goBack, onLaunch } = $props();

   // Copia de trabajo: la plantilla recibida es solo el punto de partida (untrack: no se resincroniza).
   let tpl = $state(structuredClone(untrack(() => $state.snapshot(template))));
   let editing = $state(null); // índice del paso cuyas opciones se editan
   let saveMessage = $state("");
   let saveError = $state("");
   let saving = $state(false);

   const caps = $derived({ transcription: appConfig.transcription, videoEncoding: appConfig.videoEncoding });
   const toSave = $derived(forSaving(tpl, caps));

   // Validación en vivo (sin disco): forma, conexiones, tipos, parámetros, choques de carpetas.
   const validation = usePlan(() => toSave, (t) => bridge.validate_pipeline(t), { debounceMs: 300 });
   const issues = $derived(validation.value?.issues ?? []);
   const shapeError = $derived(validation.error);
   const stepHasError = (id) => issues.some((i) => i.step === id && i.level === "error");

   // Traducir nombres va una sola vez (y primero): si ya está, no se ofrece otra vez.
   const toolOptions = $derived(
      Object.values(tools)
         .filter((t) => !FIRST_ONLY_TOOLS.has(t.id) || !tpl.steps.some((s) => s.tool === t.id))
         .map((t) => ({ value: t.id, label: t.label })),
   );
   const kindOptions = Object.keys(SOURCE_RULES).map((k) => ({ value: k, label: KIND_LABELS[k] }));

   // ── Fuentes ──────────────────────────────────────────────────────────────────

   function addSource(kind) {
      tpl.sources = [...tpl.sources, newSource(tpl, kind)];
   }

   function changeKind(source, kind) {
      source.kind = kind;
      source.rule = SOURCE_RULES[kind][0].value;
      if (kind === "subtitle") {
         customFolder[source.id] = false;
         if (!source.folder) source.folder = SUBTITLE_FOLDERS[0].value;
      } else if (source.rule === "folder") source.folder ??= "";
   }

   // Subtítulos: un desplegable con las carpetas habituales; "Otra carpeta…" muestra el campo libre.
   let customFolder = $state({}); // { [source_id]: true } = eligió "Otra carpeta…"
   let folderErrors = $state({});

   function folderChoice(source) {
      if (customFolder[source.id]) return CUSTOM_FOLDER;
      return SUBTITLE_FOLDERS.some((f) => f.value === source.folder) ? source.folder : CUSTOM_FOLDER;
   }

   function chooseSubtitleFolder(source, value) {
      customFolder[source.id] = value === CUSTOM_FOLDER;
      if (value !== CUSTOM_FOLDER) source.folder = value;
   }

   const showFolderInput = (source) =>
      source.rule === "folder" && (source.kind !== "subtitle" || folderChoice(source) === CUSTOM_FOLDER);

   async function pickFolder(source) {
      folderErrors[source.id] = "";
      const picked = await bridge.pick_folder(appConfig.baseFolder || null);
      if (!picked) return;
      const result = relativeFolder(appConfig.baseFolder, picked);
      if (result.error) folderErrors[source.id] = result.error;
      else source.folder = result.folder;
   }

   function changeRule(source, rule) {
      source.rule = rule;
      if (rule === "folder") source.folder ??= "";
   }

   // ── Pasos ────────────────────────────────────────────────────────────────────

   function addStep(toolId) {
      const step = newStep(tpl, toolId);
      // Conexión sugerida: la salida más reciente (o la primera fuente) del tipo de cada entrada.
      for (const port of tools[toolId].inputs) {
         const options = producersFor(tpl, tpl.steps.length, port, tools);
         const best = [...options].reverse().find((o) => o.value.startsWith("step:")) ?? options[0];
         if (best && port.required) step.inputs[port.name] = best.value;
      }
      tpl = insertStep(tpl, step);
   }

   function connect(step, port, ref) {
      if (ref) step.inputs[port] = ref;
      else delete step.inputs[port];
   }

   // ── Pestañas y navegación desde el mapa ─────────────────────────────────────

   let tab = $state("sources");
   const hasError = (key) => issues.some((i) => i.level === "error" && i[key]);
   const TABS = $derived([
      { id: "sources", label: "Fuentes", count: tpl.sources.length, error: hasError("source") || /^Fuente /.test(shapeError ?? "") },
      { id: "steps", label: "Pasos", count: tpl.steps.length, error: hasError("step") || /^Paso /.test(shapeError ?? "") },
   ]);

   function tabKeys(e) {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      tab = tab === "sources" ? "steps" : "sources";
      document.getElementById(`pipeline-tab-${tab}`)?.focus();
   }

   async function goTo(kind, id) {
      tab = kind === "source" ? "sources" : "steps";
      await tick();
      const card = document.getElementById(`${kind}-card-${id}`);
      card?.scrollIntoView?.({ behavior: "smooth", block: "center" });
      card?.focus({ preventScroll: true });
   }

   // ── Guardar ──────────────────────────────────────────────────────────────────

   async function save() {
      saving = true;
      saveError = "";
      saveMessage = "";
      try {
         const result = await bridge.save_pipeline_template(toSave);
         if (result.error) {
            saveError = result.error;
            return false;
         }
         const errors = result.issues.filter((i) => i.level === "error").length;
         saveMessage = errors ? `Guardado, con ${errors} error(es) por resolver.` : "Guardado.";
         return errors === 0;
      } finally {
         saving = false;
      }
   }

   async function saveAndLaunch() {
      if (await save()) onLaunch(toSave);
   }

   // ── Resumen de la validación (junto a Guardar) ───────────────────────────────
   // Una línea con el estado; con problemas, un clic despliega la lista completa.
   let showIssues = $state(false);
   const errorCount = $derived(issues.filter((i) => i.level === "error").length);
   const warningCount = $derived(issues.length - errorCount);
   const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
   const issueSummary = $derived(
      shapeError
         ? { level: "error", text: shapeError }
         : errorCount
           ? { level: "error", text: [plural(errorCount, "error", "errores"), warningCount ? plural(warningCount, "aviso", "avisos") : ""].filter(Boolean).join(" · ") }
           : warningCount
             ? { level: "warning", text: plural(warningCount, "aviso", "avisos") }
             : null,
   );
   $effect(() => {
      if (!issueSummary) showIssues = false;
   });

   const inputClass =
      "w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white placeholder-white/20 outline-none transition-colors focus:border-indigo-500/50";
</script>

<div class="flex h-full flex-col">
   <ViewHeader title="Pipeline · editar" goHome={goBack} backLabel="Pipeline" />

   <main class="flex-1 overflow-y-auto [scrollbar-gutter:stable] px-8 pb-8">
      <div class="mx-auto flex max-w-3xl flex-col gap-5 pt-8">
         <!-- Acciones, fijas arriba: a la izquierda el estado de la configuración (un clic despliega
              el detalle) y los mensajes de guardado, en una sola línea recortada para no mover nada. -->
         <div
            class="sticky top-0 z-20 -mx-2 flex h-14 items-center gap-3 bg-zinc-950/95 px-2 backdrop-blur"
            data-testid="pipeline-editor-actions"
         >
            <div class="relative flex min-w-0 flex-1 items-center gap-3">
               {#if issueSummary}
                  <button
                     type="button"
                     class="min-w-0 truncate text-left text-xs {issueSummary.level === 'error' ? 'text-red-400 hover:text-red-300' : 'text-yellow-400 hover:text-yellow-300'}"
                     aria-expanded={showIssues}
                     aria-controls="pipeline-issues"
                     title={issueSummary.text}
                     onclick={() => (showIssues = !showIssues)}
                  >{issueSummary.level === "error" ? "✕" : "⚠"} {issueSummary.text} <span class="text-white/30">{showIssues ? "▴" : "▾"}</span></button>
               {:else}
                  <span class="truncate text-xs text-emerald-400/70">✓ Sin problemas de configuración</span>
               {/if}
               {#if saveMessage}<span class="min-w-0 truncate text-xs text-emerald-400" title={saveMessage}>{saveMessage}</span>{/if}
               <!-- Si el error al guardar es el mismo que ya muestra la validación, no se repite. -->
               {#if saveError && saveError !== shapeError}<span role="alert" class="min-w-0 truncate text-xs text-red-400" title={saveError}>{saveError}</span>{/if}
               {#if showIssues}
                  <div id="pipeline-issues" class="absolute left-0 top-full z-30 mt-2 max-h-72 w-full max-w-xl overflow-y-auto rounded-lg border border-white/10 bg-zinc-900 p-3 shadow-xl">
                     <IssueList {issues} error={shapeError} template={tpl} />
                  </div>
               {/if}
            </div>
            <button type="button" class="shrink-0 rounded-lg border border-white/10 bg-white/5 px-4 py-2 text-sm text-white/80 hover:text-white disabled:opacity-40"
               disabled={saving} onclick={save}>Guardar</button>
            <button type="button" class="shrink-0 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-30"
               disabled={saving || issues.some((i) => i.level === "error") || !!shapeError} onclick={saveAndLaunch}>
               Guardar y ejecutar
            </button>
         </div>

         <Field label="Nombre del pipeline" for="pipeline-name">
            <input id="pipeline-name" type="text" bind:value={tpl.name} class={inputClass} />
         </Field>

         <!-- Conexiones y pestañas: quedan fijas justo debajo de las acciones al hacer scroll. -->
         <!-- top-14 = el alto (h-14) de la fila de acciones, que queda fija encima. -->
         <div class="sticky top-14 z-10 -mx-2 flex flex-col gap-3 bg-zinc-950/95 px-2 pt-1 backdrop-blur" data-testid="pipeline-editor-sticky">
            <section class="flex flex-col gap-1.5" aria-labelledby="pipeline-graph-title">
               <h2 id="pipeline-graph-title" class="text-xs font-medium text-white/40">Conexiones <span class="font-normal text-white/25">· clic en un nodo para ir a él</span></h2>
               {#if tpl.sources.length || tpl.steps.length}
                  <div class="max-h-44 overflow-y-auto">
                     <PipelineGraph template={tpl} {tools} {issues} onNodeClick={goTo} />
                  </div>
               {:else}
                  <p class="text-xs text-white/20">Agrega fuentes y pasos para ver cómo se conectan.</p>
               {/if}
            </section>

            <div role="tablist" aria-label="Partes del pipeline" class="flex gap-1 border-b border-white/10">
               {#each TABS as t (t.id)}
                  <button
                     type="button"
                     role="tab"
                     id="pipeline-tab-{t.id}"
                     aria-selected={tab === t.id}
                     aria-controls="pipeline-panel-{t.id}"
                     tabindex={tab === t.id ? 0 : -1}
                     class="-mb-px flex items-center gap-1.5 border-b-2 px-3 py-2 text-xs font-medium transition-colors {tab === t.id
                        ? 'border-indigo-500 text-white'
                        : 'border-transparent text-white/40 hover:text-white/70'}"
                     onclick={() => (tab = t.id)}
                     onkeydown={tabKeys}
                  >
                     {t.label} <span class="tabular-nums text-white/30">({t.count})</span>
                     {#if t.error}
                        <span class="h-1.5 w-1.5 rounded-full bg-red-400" aria-hidden="true"></span><span class="sr-only">(con errores)</span>
                     {/if}
                  </button>
               {/each}
            </div>
         </div>

         <!-- Fuentes -->
         <!-- Los dos paneles en la misma celda: el área mide lo que el más alto, y cambiar de pestaña no mueve nada. -->
         <div class="grid items-start">
            <div id="pipeline-panel-sources" role="tabpanel" style="grid-area: 1 / 1" style:visibility={tab === "sources" ? null : "hidden"} inert={tab !== "sources"} aria-labelledby="pipeline-tab-sources" class="flex flex-col gap-2">
               <div class="flex items-center justify-between">
                  <p class="text-xs text-white/40">De dónde salen los archivos.</p>
                  <div class="flex gap-3 text-xs">
                     {#each kindOptions as k (k.value)}
                        <button type="button" class="text-indigo-400 hover:text-indigo-300" onclick={() => addSource(k.value)}>
                           + <span aria-hidden="true">{KIND_ICONS[k.value]}</span> {k.label}
                        </button>
                     {/each}
                  </div>
               </div>
               {#if !tpl.sources.length}
                  <p class="text-xs text-white/20">Sin fuentes. Agrega al menos una para que los pasos tengan archivos.</p>
               {/if}
               {#each tpl.sources as source (source.id)}
                  <div
                     id="source-card-{source.id}"
                     tabindex="-1"
                     class="grid grid-cols-1 items-end gap-3 rounded-lg border border-white/10 bg-white/5 p-3 outline-none focus:border-indigo-500/50 sm:grid-cols-[1fr_7rem_1fr_auto]"
                  >
                     <Field label="Nombre" for="src-label-{source.id}" class="min-w-0">
                        <input id="src-label-{source.id}" type="text" bind:value={source.label} class={inputClass} />
                     </Field>
                     <Field label="Tipo" for="src-kind-{source.id}" class="min-w-0">
                        <Select id="src-kind-{source.id}" value={source.kind} options={kindOptions} onchange={(k) => changeKind(source, k)} />
                     </Field>
                     <Field label="Archivos" for="src-rule-{source.id}" class="min-w-0">
                        {#if source.kind === "subtitle"}
                           <Select
                              id="src-rule-{source.id}"
                              value={folderChoice(source)}
                              options={[...SUBTITLE_FOLDERS, { value: CUSTOM_FOLDER, label: "Otra carpeta…" }]}
                              onchange={(v) => chooseSubtitleFolder(source, v)}
                           />
                        {:else}
                           <Select id="src-rule-{source.id}" value={source.rule} options={SOURCE_RULES[source.kind]} onchange={(r) => changeRule(source, r)} />
                        {/if}
                     </Field>
                     <button
                        type="button"
                        class="mb-2 text-xs text-white/30 hover:text-red-400"
                        aria-label="Quitar la fuente {source.label}"
                        onclick={() => (tpl = removeNode(tpl, "source", source.id))}
                     >✕</button>
                     {#if showFolderInput(source)}
                        <Field label="Carpeta (relativa a la carpeta base)" for="src-folder-{source.id}" class="min-w-0 sm:col-span-4">
                           <div class="flex gap-2">
                              <input
                                 id="src-folder-{source.id}"
                                 type="text"
                                 bind:value={source.folder}
                                 placeholder="p. ej. transcriptions/spanish"
                                 class={inputClass}
                              />
                              <button
                                 type="button"
                                 class="shrink-0 rounded-lg border border-white/10 bg-white/5 px-3 text-xs text-white/60 hover:text-white"
                                 aria-label="Elegir la carpeta de {source.label}"
                                 onclick={() => pickFolder(source)}
                              >Elegir…</button>
                           </div>
                           {#if folderErrors[source.id]}
                              <span role="alert" class="text-xs text-red-400">{folderErrors[source.id]}</span>
                           {/if}
                        </Field>
                     {/if}
                  </div>
               {/each}
            </div>


         <!-- Pasos -->

            <div id="pipeline-panel-steps" role="tabpanel" style="grid-area: 1 / 1" style:visibility={tab === "steps" ? null : "hidden"} inert={tab !== "steps"} aria-labelledby="pipeline-tab-steps" class="flex flex-col gap-2">
               <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-xs text-white/40">Se ejecutan en este orden.</p>
                  <div class="flex flex-wrap gap-3 text-xs" role="group" aria-label="Agregar paso">
                     {#each toolOptions as t (t.value)}
                        <button type="button" class="text-indigo-400 hover:text-indigo-300" onclick={() => addStep(t.value)}>
                           + <span aria-hidden="true">{TOOL_ICONS[t.value]}</span> {t.label}
                        </button>
                     {/each}
                  </div>
               </div>
               {#each tpl.steps as step, index (step.id)}
                  {@const tool = tools[step.tool]}
                  <article
                     id="step-card-{step.id}"
                     tabindex="-1"
                     class="flex flex-col gap-3 rounded-lg border p-3 outline-none focus:border-indigo-500/50 {stepHasError(step.id) ? 'border-red-500/40 bg-red-500/5' : 'border-white/10 bg-white/5'}"
                     aria-label="Paso {index + 1}: {step.label || tool.label}"
                  >
                     <header class="flex items-center justify-between gap-2">
                        <span class="flex min-w-0 items-center gap-2 text-sm text-white/80">
                           <span class="text-white/30">{index + 1}.</span>
                           <span aria-hidden="true">{TOOL_ICONS[step.tool]}</span>
                           <span class="truncate">{tool.label}</span>
                        </span>
                        <div class="flex shrink-0 items-center gap-2 text-xs">
                           <button type="button" class="text-white/40 hover:text-white disabled:opacity-20" disabled={index === 0}
                              aria-label="Subir el paso {index + 1}" onclick={() => (tpl = moveStep(tpl, index, -1))}>↑</button>
                           <button type="button" class="text-white/40 hover:text-white disabled:opacity-20" disabled={index === tpl.steps.length - 1}
                              aria-label="Bajar el paso {index + 1}" onclick={() => (tpl = moveStep(tpl, index, 1))}>↓</button>
                           <button type="button" class="text-white/30 hover:text-red-400" aria-label="Quitar el paso {index + 1}"
                              onclick={() => (tpl = removeNode(tpl, "step", step.id))}>✕</button>
                        </div>
                     </header>

                     {#if step.tool === "translate_filenames"}
                        <p class="text-xs text-white/40">
                           Va antes que todo: traduce los nombres de los archivos y carpetas de la carpeta base y los renombra en su lugar.
                           Los pasos siguientes ya trabajan con los nombres nuevos.
                        </p>
                     {/if}
                     <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
                        {#each tool.inputs as port (port.name)}
                           <Field label="{port.label}{port.required ? '' : ' (opcional)'}" for="in-{step.id}-{port.name}" class="min-w-0">
                              <Select
                                 id="in-{step.id}-{port.name}"
                                 value={step.inputs[port.name] ?? ""}
                                 options={[{ value: "", label: "— sin conectar —" }, ...producersFor(tpl, index, port, tools)]}
                                 onchange={(ref) => connect(step, port.name, ref)}
                              />
                           </Field>
                        {/each}
                     </div>

                     <div class="flex flex-wrap items-center gap-3">
                        {#if tool.remote}
                           <SegmentedControl
                              label="Dónde se ejecuta el paso {index + 1}"
                              size="sm"
                              value={step.target}
                              options={[{ value: "local", label: "Esta PC" }, { value: "remote", label: "Mediador" }]}
                              onchange={(v) => (step.target = v)}
                           />
                        {/if}
                        {#if !FIRST_ONLY_TOOLS.has(step.tool)}
                           <SegmentedControl
                              label="Qué hacer con lo ya hecho en el paso {index + 1}"
                              size="sm"
                              value={step.on_existing}
                              options={[{ value: "skip", label: "Omitir lo ya hecho" }, { value: "overwrite", label: "Rehacer todo" }]}
                              onchange={(v) => (step.on_existing = v)}
                           />
                        {/if}
                        <button type="button" class="text-xs text-indigo-400 hover:text-indigo-300" onclick={() => (editing = index)}>
                           Opciones…
                        </button>
                        <span class="min-w-0 truncate text-xs text-white/30">{summarize(step.tool, toSave.steps[index]?.params)}</span>
                     </div>
                  </article>
               {/each}

            </div>
         </div>

      </div>
   </main>
</div>

{#if editing !== null && tpl.steps[editing]}
   <StepOptionsModal step={tpl.steps[editing]} tool={tools[tpl.steps[editing].tool]} onClose={() => (editing = null)} />
{/if}
