<script>
   /**
    * PipelineHome.svelte
    * ────────────────────
    * Plantillas guardadas (editar, ejecutar, duplicar, borrar), una nueva (vacía o desde la de
    * referencia ASMR) y las ejecuciones recientes.
    */

   import { bridge } from "@shared/services/bridge.svelte.js";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import ConfirmModal from "@shared/ui/ConfirmModal.svelte";
   import { RUN_STATE_LABELS, emptyTemplate, uniqueId } from "./pipelineTools.js";

   let { goHome, catalog, onEdit, onLaunch, onOpenRun } = $props();

   let templates = $state([]);
   let runs = $state([]);
   let error = $state("");
   let loaded = $state(false);
   let toDelete = $state(null);

   async function load() {
      try {
         [templates, runs] = await Promise.all([bridge.list_pipeline_templates(), bridge.list_pipeline_runs()]);
      } catch (err) {
         error = err instanceof Error ? err.message : String(err);
      } finally {
         loaded = true;
      }
   }

   $effect(() => {
      load();
   });

   async function open(id, then) {
      const t = await bridge.get_pipeline_template(id);
      if (t) then(t);
      else error = "No se pudo leer la plantilla.";
   }

   function fromReference() {
      const taken = new Set(templates.map((t) => t.id));
      onEdit({ ...catalog.default_template, id: uniqueId(catalog.default_template.id, taken) });
   }

   function blank() {
      const taken = new Set(templates.map((t) => t.id));
      const t = emptyTemplate();
      onEdit({ ...t, id: uniqueId("pipeline", taken) });
   }

   async function duplicate(id) {
      const t = await bridge.get_pipeline_template(id);
      if (!t) return;
      const taken = new Set(templates.map((x) => x.id));
      onEdit({ ...t, id: uniqueId(`${t.id}-copia`, taken), name: `${t.name} (copia)` });
   }

   async function confirmDelete() {
      await bridge.delete_pipeline_template(toDelete.id);
      toDelete = null;
      await load();
   }

   const fmtDate = (epoch) => (epoch ? new Date(epoch * 1000).toLocaleString() : "");
</script>

<div class="flex h-full flex-col">
   <ViewHeader title="Pipeline" {goHome} />

   <main class="flex-1 overflow-y-auto px-8 py-10">
      <div class="mx-auto flex max-w-3xl flex-col gap-8">
         {#if error}
            <span role="alert" class="text-xs text-red-400">{error}</span>
         {/if}

         <section class="flex flex-col gap-3" aria-labelledby="pipeline-templates-title">
            <div class="flex items-center justify-between px-1">
               <h2 id="pipeline-templates-title" class="text-xs font-medium text-white/40">Plantillas</h2>
               <div class="flex gap-3">
                  <button type="button" class="text-xs text-indigo-400 hover:text-indigo-300" onclick={fromReference}>
                     + Desde la plantilla ASMR
                  </button>
                  <button type="button" class="text-xs text-white/40 hover:text-white/70" onclick={blank}>+ Vacía</button>
               </div>
            </div>

            <!-- Mismo alto mínimo cargando, vacío o con una plantilla: lo de abajo no salta al cargar. -->
            {#if !loaded}
               <p class="flex min-h-16 items-center justify-center rounded-lg border border-dashed border-white/10 px-4 text-xs text-white/20">
                  Cargando…
               </p>
            {:else if !templates.length}
               <p class="flex min-h-16 items-center justify-center rounded-lg border border-dashed border-white/10 px-4 text-center text-xs text-white/30">
                  Todavía no hay plantillas. Empieza desde la de ASMR (transcribir, traducir y video con subtítulos)
                  o desde una vacía.
               </p>
            {:else}
               <ul class="flex min-h-16 flex-col gap-2">
                  {#each templates as t (t.id)}
                     <li class="flex items-center justify-between gap-3 rounded-lg border border-white/10 bg-white/5 px-4 py-3">
                        <span class="min-w-0 truncate text-sm text-white/80">{t.name}</span>
                        <div class="flex shrink-0 items-center gap-3 text-xs">
                           <button type="button" class="rounded-md bg-indigo-600 px-3 py-1.5 font-medium text-white hover:bg-indigo-500"
                              onclick={() => open(t.id, onLaunch)}>Ejecutar</button>
                           <button type="button" class="text-white/50 hover:text-white" onclick={() => open(t.id, onEdit)}>Editar</button>
                           <button type="button" class="text-white/50 hover:text-white" onclick={() => duplicate(t.id)}>Duplicar</button>
                           <button type="button" class="text-white/30 hover:text-red-400" onclick={() => (toDelete = t)}
                              aria-label="Borrar {t.name}">Borrar</button>
                        </div>
                     </li>
                  {/each}
               </ul>
            {/if}
         </section>

         <section class="flex flex-col gap-3" aria-labelledby="pipeline-runs-title">
            <h2 id="pipeline-runs-title" class="px-1 text-xs font-medium text-white/40">Ejecuciones recientes</h2>
            {#if !loaded}
               <p class="px-1 text-xs text-white/20">Cargando…</p>
            {:else if !runs.length}
               <p class="px-1 text-xs text-white/20">Sin ejecuciones todavía.</p>
            {:else}
               <ul class="flex flex-col gap-1">
                  {#each runs.slice(0, 10) as r (r.run_id)}
                     <li>
                        <button
                           type="button"
                           class="flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left text-xs text-white/60 hover:bg-white/5"
                           onclick={() => onOpenRun(r.run_id)}
                        >
                           <span class="min-w-0 truncate">{r.name} <span class="text-white/25">· {r.base_folder}</span></span>
                           <span class="shrink-0 text-white/40">{RUN_STATE_LABELS[r.state] ?? r.state} · {fmtDate(r.created_at)}</span>
                        </button>
                     </li>
                  {/each}
               </ul>
            {/if}
         </section>
      </div>
   </main>
</div>

{#if toDelete}
   <ConfirmModal
      title="Borrar plantilla"
      message={`Se borrará «${toDelete.name}». Las ejecuciones guardadas no se tocan.`}
      confirmLabel="Borrar"
      cancelLabel="Cancelar"
      danger={true}
      onConfirm={confirmDelete}
      onCancel={() => (toDelete = null)}
   />
{/if}
