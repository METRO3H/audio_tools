<script>
   /**
    * OptimizeImageFields.svelte
    * ───────────────────────────
    * El campo de peso máximo de Optimizar imagen, con su aviso si el valor no vale. Lo usan la vista
    * de la tool y los pasos del Pipeline.
    *
    * Props:
    *   values  { maxKb: number }
    */

   import Field from "@shared/ui/Field.svelte";
   import { OPTIMIZE_MIN_KB, OPTIMIZE_MAX_KB, isValidMaxKb } from "./optimizeImageOptions.js";

   let { values } = $props();
</script>

<Field
   label="Peso máximo (kb)"
   for="optimize-max-kb"
   help={`Las imágenes más pesadas se guardan como <nombre>_opt.jpg junto al original. Entre ${OPTIMIZE_MIN_KB} y ${OPTIMIZE_MAX_KB} kb.`}
>
   <input
      id="optimize-max-kb"
      type="number"
      bind:value={values.maxKb}
      min={OPTIMIZE_MIN_KB}
      max={OPTIMIZE_MAX_KB}
      step="1"
      class="w-28 rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-center text-sm text-white outline-none transition-colors focus:border-indigo-500/50"
   />
</Field>
{#if !isValidMaxKb(values.maxKb)}
   <span role="alert" class="text-xs text-red-400">
      El peso máximo debe ser un número entero entre {OPTIMIZE_MIN_KB} y {OPTIMIZE_MAX_KB} kb.
   </span>
{/if}
