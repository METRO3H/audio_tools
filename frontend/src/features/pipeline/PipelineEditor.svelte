<script>
   /**
    * PipelineEditor.svelte
    * ──────────────────────
    * Editor de una plantilla: nombre, fuentes (de dónde salen los archivos), pasos en orden de
    * ejecución con sus conexiones, dónde corre cada uno, qué hacer con lo ya hecho y sus opciones (los
    * mismos formularios que la tool). La validación del backend se pide en vivo y marca cada paso.
    *
    * Props:
    *   template  la plantilla (forma del editor: ver pipelineTools.forEditing)
    *   tools     catálogo del backend indexado por id
    *   goBack    volver a la lista
    *   onLaunch  function(template) — ir a ejecutarla (después de guardarla)
    */

   import { untrack } from "svelte";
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
      SOURCE_RULES,
      TOOL_ICONS,
      forSaving,
      moveStep,
      newSource,
      newStep,
      producersFor,
      removeNode,
      summarize,
   } from "./pipelineTools.js";

   let { template, tools, goBack, onLaunch } = $props();

   // Copia de trabajo: la plantilla recibida es solo el punto de partida (untrack: no se resincroniza).
   let tpl = $state(structuredClone(untrack(() => $state.snapshot(template))));
   let toolToAdd = $state("transcribe");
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

   const toolOptions = $derived(Object.values(tools).map((t) => ({ value: t.id, label: t.label })));
   const kindOptions = Object.keys(SOURCE_RULES).map((k) => ({ value: k, label: KIND_LABELS[k] }));

   // ── Fuentes ──────────────────────────────────────────────────────────────────

   function addSource(kind) {
      tpl.sources = [...tpl.sources, newSource(tpl, kind)];
   }

   function changeKind(source, kind) {
      source.kind = kind;
      source.rule = SOURCE_RULES[kind][0].value;
      if (source.rule === "folder") source.folder ??= "";
   }

   function changeRule(source, rule) {
      source.rule = rule;
      if (rule === "folder") source.folder ??= "";
   }

   // ── Pasos ────────────────────────────────────────────────────────────────────

   function addStep() {
      const step = newStep(tpl, toolToAdd);
      // Conexión sugerida: la salida más reciente (o la primera fuente) del tipo de cada entrada.
      for (const port of tools[toolToAdd].inputs) {
         const options = producersFor(tpl, tpl.steps.length, port, tools);
         const best = [...options].reverse().find((o) => o.value.startsWith("step:")) ?? options[0];
         if (best && port.required) step.inputs[port.name] = best.value;
      }
      tpl.steps = [...tpl.steps, step];
   }

   function connect(step, port, ref) {
      if (ref) step.inputs[port] = ref;
      else delete step.inputs[port];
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

   const inputClass =
      "w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white placeholder-white/20 outline-none transition-colors focus:border-indigo-500/50";
</script>

<div class="flex h-full flex-col">
   <ViewHeader title="Pipeline · editar" goHome={goBack} backLabel="Pipeline" />

   <main class="flex-1 overflow-y-auto px-8 py-8">
      <div class="mx-auto flex max-w-3xl flex-col gap-6">
         <Field label="Nombre del pipeline" for="pipeline-name">
            <input id="pipeline-name" type="text" bind:value={tpl.name} class={inputClass} />
         </Field>

         <!-- Fuentes -->
         <section class="flex flex-col gap-2" aria-labelledby="pipeline-sources-title">
            <div class="flex items-center justify-between">
               <h2 id="pipeline-sources-title" class="text-xs font-medium text-white/40">Fuentes (de dónde salen los archivos)</h2>
               <div class="flex gap-3 text-xs">
                  {#each kindOptions as k (k.value)}
                     <button type="button" class="text-indigo-400 hover:text-indigo-300" onclick={() => addSource(k.value)}>
                        + {k.label}
                     </button>
                  {/each}
               </div>
            </div>
            {#if !tpl.sources.length}
               <p class="text-xs text-white/20">Sin fuentes. Agrega al menos una para que los pasos tengan archivos.</p>
            {/if}
            {#each tpl.sources as source (source.id)}
               <div class="grid grid-cols-1 items-end gap-3 rounded-lg border border-white/10 bg-white/5 p-3 sm:grid-cols-[1fr_7rem_1fr_auto]">
                  <Field label="Nombre" for="src-label-{source.id}" class="min-w-0">
                     <input id="src-label-{source.id}" type="text" bind:value={source.label} class={inputClass} />
                  </Field>
                  <Field label="Tipo" for="src-kind-{source.id}" class="min-w-0">
                     <Select id="src-kind-{source.id}" value={source.kind} options={kindOptions} onchange={(k) => changeKind(source, k)} />
                  </Field>
                  <Field label="Archivos" for="src-rule-{source.id}" class="min-w-0">
                     <Select id="src-rule-{source.id}" value={source.rule} options={SOURCE_RULES[source.kind]} onchange={(r) => changeRule(source, r)} />
                  </Field>
                  <button
                     type="button"
                     class="mb-2 text-xs text-white/30 hover:text-red-400"
                     aria-label="Quitar la fuente {source.label}"
                     onclick={() => (tpl = removeNode(tpl, "source", source.id))}
                  >✕</button>
                  {#if source.rule === "folder"}
                     <Field label="Carpeta (relativa a la carpeta base)" for="src-folder-{source.id}" class="min-w-0 sm:col-span-4">
                        <input
                           id="src-folder-{source.id}"
                           type="text"
                           bind:value={source.folder}
                           placeholder="p. ej. transcriptions/japanese"
                           class={inputClass}
                        />
                     </Field>
                  {/if}
               </div>
            {/each}
         </section>

         <!-- Pasos -->
         <section class="flex flex-col gap-2" aria-labelledby="pipeline-steps-title">
            <h2 id="pipeline-steps-title" class="text-xs font-medium text-white/40">Pasos (se ejecutan en este orden)</h2>
            {#each tpl.steps as step, index (step.id)}
               {@const tool = tools[step.tool]}
               <article
                  class="flex flex-col gap-3 rounded-lg border p-3 {stepHasError(step.id) ? 'border-red-500/40 bg-red-500/5' : 'border-white/10 bg-white/5'}"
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
                     <SegmentedControl
                        label="Qué hacer con lo ya hecho en el paso {index + 1}"
                        size="sm"
                        value={step.on_existing}
                        options={[{ value: "skip", label: "Omitir lo ya hecho" }, { value: "overwrite", label: "Rehacer todo" }]}
                        onchange={(v) => (step.on_existing = v)}
                     />
                     <button type="button" class="text-xs text-indigo-400 hover:text-indigo-300" onclick={() => (editing = index)}>
                        Opciones…
                     </button>
                     <span class="min-w-0 truncate text-xs text-white/30">{summarize(step.tool, toSave.steps[index]?.params)}</span>
                  </div>
               </article>
            {/each}

            <div class="flex items-end gap-2">
               <Field label="Agregar paso" for="pipeline-add-tool" class="min-w-0 flex-1">
                  <Select id="pipeline-add-tool" value={toolToAdd} options={toolOptions} onchange={(v) => (toolToAdd = v)} />
               </Field>
               <button type="button" class="rounded-lg border border-white/10 bg-white/5 px-4 py-2 text-sm text-white/70 hover:text-white" onclick={addStep}>
                  Agregar
               </button>
            </div>
         </section>

         {#if tpl.steps.length}
            <section class="flex flex-col gap-2" aria-labelledby="pipeline-graph-title">
               <h2 id="pipeline-graph-title" class="text-xs font-medium text-white/40">Conexiones</h2>
               <PipelineGraph template={tpl} {tools} {issues} />
            </section>
         {/if}


         <div class="flex flex-wrap items-center gap-3 border-t border-white/5 pt-4">
            <button type="button" class="rounded-lg border border-white/10 bg-white/5 px-4 py-2 text-sm text-white/80 hover:text-white disabled:opacity-40"
               disabled={saving} onclick={save}>Guardar</button>
            <button type="button" class="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-30"
               disabled={saving || issues.some((i) => i.level === "error") || !!shapeError} onclick={saveAndLaunch}>
               Guardar y ejecutar
            </button>
            {#if saveMessage}<span class="text-xs text-emerald-400">{saveMessage}</span>{/if}
            {#if saveError}<span role="alert" class="text-xs text-red-400">{saveError}</span>{/if}
         </div>

         <!-- Debajo de los botones: la lista cambia de largo con cada validación. -->
         <IssueList {issues} error={shapeError} template={tpl} />
      </div>
   </main>
</div>

{#if editing !== null && tpl.steps[editing]}
   <StepOptionsModal step={tpl.steps[editing]} tool={tools[tpl.steps[editing].tool]} onClose={() => (editing = null)} />
{/if}
