<script>
   /**
    * IssueList.svelte
    * ─────────────────
    * Los problemas de validación del backend (errores y avisos), cada uno con el paso o la fuente
    * a la que se refiere.
    *
    * Props:
    *   issues    [{ level, step?, source?, port?, message }]
    *   error     un error de forma (la plantilla no se pudo leer), o ""
    *   template  para nombrar pasos y fuentes
    */

   let { issues = [], error = "", template } = $props();

   function where(issue) {
      if (issue.step) {
         const index = template.steps.findIndex((s) => s.id === issue.step);
         return index >= 0 ? `Paso ${index + 1}` : "";
      }
      if (issue.source) return "Fuente";
      return "";
   }

   const errors = $derived(issues.filter((i) => i.level === "error"));
   const warnings = $derived(issues.filter((i) => i.level !== "error"));
</script>

{#if error || issues.length}
   <section class="flex flex-col gap-1.5" aria-label="Validación">
      {#if error}
         <p role="alert" class="text-xs text-red-400">{error}</p>
      {/if}
      {#each errors as issue, i (i)}
         <p class="text-xs text-red-400" data-level="error">
            {#if where(issue)}<span class="text-red-400/60">{where(issue)} · </span>{/if}{issue.message}
         </p>
      {/each}
      {#each warnings as issue, i (i)}
         <p class="text-xs text-yellow-400" data-level="warning">
            {#if where(issue)}<span class="text-yellow-400/60">{where(issue)} · </span>{/if}{issue.message}
         </p>
      {/each}
   </section>
{:else}
   <p class="text-xs text-emerald-400/70">✓ Sin problemas de configuración.</p>
{/if}
