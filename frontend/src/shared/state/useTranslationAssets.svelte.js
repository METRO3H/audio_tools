/**
 * useTranslationAssets.svelte.js
 * ───────────────────────────────
 * Los textos que acompañan a una traducción y su idioma de origen, compartidos por las tres tools
 * de Translate (.srt, capítulos, nombres de archivo):
 *
 *   - el PROMPT de traducción: uno por idioma y por tool (`kind` = "srt" | "chapters" | "filenames");
 *   - el GLOSSARY: uno por idioma, el mismo para las tres tools;
 *   - el prompt EXTRACTOR de work info: uno solo para todo (shared/work_info_extraction.txt).
 *
 *   const config = persisted("translate_srt_config", { selectedLanguage: "", ... });
 *   const assets = useTranslationAssets({ kind: "srt", config });
 *   assets.languages / assets.language
 *   assets.prompt = "…"          // editar marca promptDirty (igual glossary y workInfoPrompt)
 *   await assets.selectLanguage("chinese");   // carga el prompt y el glossary de ese idioma
 *   await assets.savePrompt();  await assets.saveGlossary();  await assets.saveWorkInfoPrompt();
 *
 * El idioma se guarda en `config.selectedLanguage` (la clave de localStorage es de cada vista). Al
 * montar se cargan el prompt y el glossary del idioma guardado: antes solo se cargaban cuando NO
 * había idioma guardado, así que desde la segunda sesión se traducía con el prompt vacío.
 */

import { bridge } from "@shared/services/bridge.svelte.js";

const DEFAULT_LANGUAGE = "japanese";

/**
 * @param {{ kind: "srt" | "chapters" | "filenames", config: { selectedLanguage: string } }} options
 */
export function useTranslationAssets({ kind, config }) {
   let languages = $state([]);
   let prompt = $state("");
   let promptDirty = $state(false);
   let glossary = $state("");
   let glossaryDirty = $state(false);
   let workInfoPrompt = $state("");
   let workInfoPromptDirty = $state(false);

   // Si se cambia de idioma mientras otro todavía se está cargando, solo cuenta el último.
   let loading = 0;

   async function loadLanguage(lang) {
      const mine = ++loading;
      const [loadedPrompt, loadedGlossary] = await Promise.all([
         bridge.get_translation_prompt(lang, kind),
         bridge.get_glossary(lang),
      ]);
      if (mine !== loading) return;
      prompt = loadedPrompt ?? "";
      glossary = loadedGlossary ?? "";
      promptDirty = false;
      glossaryDirty = false;
   }

   async function init() {
      languages = (await bridge.list_prompt_languages()) ?? [];
      // Un idioma guardado que ya no existe (se borró su carpeta de prompts) vuelve al de por defecto.
      if (languages.length && !languages.includes(config.selectedLanguage)) {
         config.selectedLanguage = languages.includes(DEFAULT_LANGUAGE) ? DEFAULT_LANGUAGE : languages[0];
      }
      const [, loadedWorkInfoPrompt] = await Promise.all([
         config.selectedLanguage && loading === 0 ? loadLanguage(config.selectedLanguage) : null,
         bridge.get_shared_prompt("work_info_extraction"),
      ]);
      workInfoPrompt = loadedWorkInfoPrompt ?? "";
      workInfoPromptDirty = false;
   }

   const ready = init();

   return {
      /** Se resuelve cuando terminó la carga inicial (útil en tests). */
      ready,

      get languages() {
         return languages;
      },
      get language() {
         return config.selectedLanguage;
      },

      get prompt() {
         return prompt;
      },
      set prompt(value) {
         prompt = value;
         promptDirty = true;
      },
      get promptDirty() {
         return promptDirty;
      },

      get glossary() {
         return glossary;
      },
      set glossary(value) {
         glossary = value;
         glossaryDirty = true;
      },
      get glossaryDirty() {
         return glossaryDirty;
      },

      get workInfoPrompt() {
         return workInfoPrompt;
      },
      set workInfoPrompt(value) {
         workInfoPrompt = value;
         workInfoPromptDirty = true;
      },
      get workInfoPromptDirty() {
         return workInfoPromptDirty;
      },

      async selectLanguage(lang) {
         config.selectedLanguage = lang;
         await loadLanguage(lang);
      },

      async savePrompt() {
         await bridge.save_translation_prompt(config.selectedLanguage, kind, prompt);
         promptDirty = false;
      },
      async saveGlossary() {
         await bridge.save_glossary(config.selectedLanguage, glossary);
         glossaryDirty = false;
      },
      async saveWorkInfoPrompt() {
         await bridge.save_shared_prompt("work_info_extraction", workInfoPrompt);
         workInfoPromptDirty = false;
      },
   };
}
