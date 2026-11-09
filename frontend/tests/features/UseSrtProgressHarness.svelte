<script>
   // Monta useSrtProgress dentro de un componente y entrega al test el objeto que devuelve.
   import { useSrtProgress } from "@translate/srt/useSrtProgress.svelte.js";
   let { onready, onCancel } = $props();
   const run = useSrtProgress({ onCancel });
   onready?.(run);
</script>
