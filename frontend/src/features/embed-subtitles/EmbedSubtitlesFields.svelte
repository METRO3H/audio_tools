<script>
   /**
    * EmbedSubtitlesFields.svelte
    * ────────────────────────────
    * Opciones de Incrustar subtítulos (idioma de la pista y subcarpeta de salida). Lo usan la vista
    * de la tool y los pasos del Pipeline: `values` es el objeto que se edita (un persisted() en la
    * tool, los parámetros del paso en el Pipeline).
    *
    * Props:
    *   values   { language: string, outputSubfolder: string }
    *   idPrefix prefijo de los id (dos instancias en la misma pantalla no deben chocar)
    */

   import Field from "@shared/ui/Field.svelte";
   import Select from "@shared/ui/Select.svelte";
   import { EMBED_SUBTITLE_LANGUAGES, EMBED_DEFAULT_SUBFOLDER } from "./languages.js";

   let { values, idPrefix = "embed" } = $props();
</script>

<div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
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

   <Field
      label="Subcarpeta de salida"
      for="{idPrefix}-output-subfolder"
      class="min-w-0"
      help="Los videos con subtítulos se guardan en ./videos/[subcarpeta], con el mismo nombre. El original no se toca."
   >
      <input
         id="{idPrefix}-output-subfolder"
         type="text"
         value={values.outputSubfolder}
         oninput={(e) => (values.outputSubfolder = e.currentTarget.value)}
         placeholder={EMBED_DEFAULT_SUBFOLDER}
         class="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white placeholder-white/20 outline-none transition-colors focus:border-indigo-500/50"
      />
   </Field>
</div>
