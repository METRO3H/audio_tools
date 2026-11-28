<script>
   /**
    * EmbedSubtitlesFields.svelte
    * ────────────────────────────
    * Opciones de Incrustar subtítulos (el idioma de la pista; la pista se agrega al propio video, no
    * hay carpeta de salida). Lo usan la vista de la tool y los pasos del Pipeline: `values` es el
    * objeto que se edita (un persisted() en la tool, los parámetros del paso en el Pipeline).
    *
    * Props:
    *   values   { language: string }
    *   idPrefix prefijo de los id (dos instancias en la misma pantalla no deben chocar)
    */

   import Field from "@shared/ui/Field.svelte";
   import Select from "@shared/ui/Select.svelte";
   import { EMBED_SUBTITLE_LANGUAGES } from "./languages.js";

   let { values, idPrefix = "embed" } = $props();
</script>

<div class="flex flex-col gap-2">
   <Field
      label="Idioma de la pista"
      for="{idPrefix}-language"
      class="min-w-0"
      help="El idioma con el que el reproductor muestra la pista de subtítulos."
   >
      <Select
         id="{idPrefix}-language"
         value={values.language}
         options={EMBED_SUBTITLE_LANGUAGES}
         onchange={(v) => (values.language = v)}
      />
   </Field>
   <p class="text-xs text-white/40">
      La pista se agrega al propio video, sin crear una copia. Si el video ya tenía subtítulos, se
      reemplazan.
   </p>
</div>
