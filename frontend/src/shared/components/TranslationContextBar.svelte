<script>
   /**
    * TranslationContextBar.svelte
    * ─────────────────────────────
    * El bloque "con qué se traduce" de las tres tools de Translate: el idioma de origen (a la vista)
    * y los botones Prompt, Glossary e Info, cada uno con su modal. Cada tool conserva su propio
    * prompt de traducción (`assets` se crea con su `kind`); el glossary y el prompt extractor de
    * work info son los mismos para las tres.
    *
    *   const assets = useTranslationAssets({ kind: "chapters", config });
    *   <TranslationContextBar {assets} bind:publisherInfo />
    *   <TranslationContextBar {assets} bind:publisherInfo withTitle bind:title />   // .srt
    *
    * Props:
    *   assets           lo que devuelve useTranslationAssets
    *   publisherInfo    $bindable: info del publisher (se edita en el modal Info)
    *   withTitle        el modal Info pide también el título original (.srt)
    *   title            $bindable: título original
    *   infoPlaceholder  texto de ayuda del campo de info
    */

   import Field from "@shared/ui/Field.svelte";
   import Select from "@shared/ui/Select.svelte";
   import PromptEditorModal from "@shared/components/PromptEditorModal.svelte";
   import WorkInfoModal from "@shared/components/WorkInfoModal.svelte";

   let {
      assets,
      publisherInfo = $bindable(""),
      withTitle = false,
      title = $bindable(""),
      infoPlaceholder = undefined,
   } = $props();

   let open = $state(null); // null | "prompt" | "glossary" | "info"

   const languageLabel = (lang) => (lang ? lang.charAt(0).toUpperCase() + lang.slice(1) : "");
   const infoFilled = $derived(!!publisherInfo.trim() || (withTitle && !!title.trim()));

   const BUTTON =
      "flex items-center justify-between rounded-lg border px-3 py-2 text-xs text-left transition-colors";
</script>

<div class="flex flex-col gap-3">
   <Field
      label="Idioma de origen"
      for="translation-language"
      help="Elige qué prompt y qué glossary se usan. Cada idioma tiene los suyos, en core/translation/prompts/."
   >
      <Select
         id="translation-language"
         value={assets.language}
         options={assets.languages.map((lang) => ({ value: lang, label: languageLabel(lang) }))}
         onchange={assets.selectLanguage}
         disabled={!assets.languages.length}
      />
   </Field>

   <div class="grid grid-cols-3 gap-2">
      <button
         class="{BUTTON} border-white/10 bg-white/5 hover:border-white/20"
         onclick={() => (open = "prompt")}
      >
         <span class="truncate text-white/60">Prompt</span>
         {#if assets.promptDirty}<span class="ml-2 shrink-0 text-yellow-400" title="Sin guardar">●</span>{/if}
      </button>

      <button
         class="{BUTTON} border-white/10 bg-white/5 hover:border-white/20"
         onclick={() => (open = "glossary")}
      >
         <span class="truncate text-white/60">Glossary</span>
         {#if assets.glossaryDirty}<span class="ml-2 shrink-0 text-yellow-400" title="Sin guardar">●</span>{/if}
      </button>

      <!-- Info es opcional: se tiñe de esmeralda con un ✓ cuando tiene contenido. -->
      <button
         class="{BUTTON} {infoFilled
            ? 'border-emerald-500/30 bg-emerald-500/5 hover:border-emerald-500/50'
            : 'border-white/10 bg-white/5 hover:border-white/20'}"
         onclick={() => (open = "info")}
      >
         <span class="truncate {infoFilled ? 'text-white/80' : 'text-white/60'}">{withTitle ? "Título/info" : "Info"}</span>
         <span class="ml-2 shrink-0 {infoFilled ? 'font-medium text-emerald-400' : 'text-white/20'}">{infoFilled ? "✓" : "—"}</span>
      </button>
   </div>
</div>

{#if open === "prompt"}
   <PromptEditorModal
      title="Prompt"
      languages={assets.languages}
      selectedLanguage={assets.language}
      onSelectLanguage={assets.selectLanguage}
      bind:value={assets.prompt}
      dirty={assets.promptDirty}
      onSave={assets.savePrompt}
      onClose={() => (open = null)}
   />
{:else if open === "glossary"}
   <PromptEditorModal
      title="Glossary"
      description="Términos fijos por idioma, compartidos entre .srt, capítulos y nombres de archivo: se inyectan solos en el prompt final."
      languages={assets.languages}
      selectedLanguage={assets.language}
      onSelectLanguage={assets.selectLanguage}
      bind:value={assets.glossary}
      dirty={assets.glossaryDirty}
      onSave={assets.saveGlossary}
      onClose={() => (open = null)}
   />
{:else if open === "info"}
   <WorkInfoModal
      {assets}
      bind:publisherInfo
      {withTitle}
      bind:title
      placeholder={infoPlaceholder}
      onClose={() => (open = null)}
   />
{/if}
