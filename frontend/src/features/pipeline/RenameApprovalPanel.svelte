<script>
   /**
    * RenameApprovalPanel.svelte
    * ───────────────────────────
    * La confirmación del paso «Traducir nombres» cuando tiene «Pedir confirmación»: el pipeline
    * está detenido (estado `awaiting`) con la propuesta en `step.approval` — una fila por nombre
    * ({ key, old, new, files, conflict }). Cada nombre nuevo se puede editar o dejar sin cambiar;
    * los que tienen conflicto arrancan desmarcados (el backend los vuelve a revisar al aplicar).
    *
    * Props:
    *   runId   la ejecución
    *   step    el paso (de la ejecución en vivo)
    */
   import { untrack } from "svelte";
   import { bridge } from "@shared/services/bridge.svelte.js";

   let { runId, step } = $props();

   // Copia editable: se arma una vez (el componente se vuelve a montar con cada propuesta nueva).
   let rows = $state(untrack(() => (step.approval ?? []).map((r) => ({ ...r, apply: !r.conflict }))));
   let sending = $state(false);
   let error = $state("");

   const chosen = $derived(rows.filter((r) => r.apply && r.new.trim()).length);

   async function send(apply) {
      sending = true;
      error = "";
      try {
         const decisions = rows.map((r) => ({ key: r.key, new: r.new.trim(), apply: apply && r.apply && !!r.new.trim() }));
         const result = await bridge.approve_pipeline_renames(runId, decisions);
         if (result?.error) error = result.error;
      } catch (err) {
         error = err instanceof Error ? err.message : String(err);
      } finally {
         sending = false;
      }
   }

   const inputClass =
      "w-full min-w-0 rounded-md border border-white/10 bg-white/5 px-2 py-1 text-xs text-white outline-none transition-colors focus:border-indigo-500/50";
</script>

<section class="flex flex-col gap-3 rounded-lg border border-indigo-500/30 bg-indigo-500/5 p-3" aria-labelledby="rename-approval-title">
   <div class="flex flex-col gap-1">
      <h2 id="rename-approval-title" class="text-sm text-white/80">Confirma los nombres traducidos</h2>
      <p class="text-xs text-white/40">
         El pipeline sigue cuando confirmas. Cada nombre se aplica a todos sus archivos (audios/se, audios/noSe…); la extensión no cambia.
      </p>
   </div>

   {#if rows.length}
      <div class="max-h-80 overflow-y-auto rounded-md border border-white/5">
         <table class="w-full text-xs">
            <thead>
               <tr class="text-white/40">
                  <th scope="col" class="w-8 px-2 py-2 font-normal"><span class="sr-only">Renombrar</span></th>
                  <th scope="col" class="px-2 py-2 text-left font-normal">Nombre actual</th>
                  <th scope="col" class="px-2 py-2 text-left font-normal">Nombre nuevo</th>
               </tr>
            </thead>
            <tbody>
               {#each rows as row, i (row.key)}
                  <tr class="align-top odd:bg-white/5">
                     <td class="px-2 py-1.5 text-center">
                        <input type="checkbox" bind:checked={row.apply} aria-label="Renombrar {row.old}" />
                     </td>
                     <td class="max-w-56 px-2 py-1.5 text-white/60">
                        <span class="block truncate" title={row.files.join("\n")}>{row.old}</span>
                        <span class="text-white/25">{row.is_dir ? "carpeta" : `${row.files.length} archivo(s)`}</span>
                     </td>
                     <td class="px-2 py-1.5">
                        <input type="text" bind:value={row.new} class={inputClass} disabled={!row.apply}
                           aria-label="Nombre nuevo para {row.old}" id="rename-new-{i}" />
                        {#if row.conflict}<span class="mt-1 block text-yellow-400">{row.conflict}</span>{/if}
                     </td>
                  </tr>
               {/each}
            </tbody>
         </table>
      </div>
   {:else}
      <p class="text-xs text-white/40">El modelo dejó todos los nombres igual: no hay nada que renombrar.</p>
   {/if}

   <div class="flex flex-wrap items-center justify-end gap-2">
      {#if error}<span role="alert" class="mr-auto text-xs text-red-400">{error}</span>{/if}
      <button type="button" class="rounded-lg border border-white/10 px-3 py-1.5 text-xs text-white/70 hover:text-white disabled:opacity-40"
         disabled={sending} onclick={() => send(false)}>Seguir sin renombrar</button>
      <button type="button" class="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-40"
         disabled={sending || (rows.length > 0 && chosen === 0)} onclick={() => send(true)}>
         {rows.length ? `Renombrar ${chosen} y seguir` : "Seguir"}
      </button>
   </div>
</section>
