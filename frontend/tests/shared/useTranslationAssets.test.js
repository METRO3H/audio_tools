import { vi, describe, it, expect, beforeEach } from "vitest";

const bridge = vi.hoisted(() => {
   const fns = {};
   return new Proxy(fns, { get: (target, key) => (target[key] ??= vi.fn()) });
});
vi.mock("@shared/services/bridge.svelte.js", () => ({ bridge }));

import { useTranslationAssets } from "@shared/state/useTranslationAssets.svelte.js";

beforeEach(() => {
   vi.resetAllMocks();
   bridge.list_prompt_languages.mockResolvedValue(["chinese", "japanese"]);
   bridge.get_translation_prompt.mockImplementation(async (lang, kind) => `prompt ${kind} ${lang}`);
   bridge.get_glossary.mockImplementation(async (lang) => `glossary ${lang}`);
   bridge.get_shared_prompt.mockResolvedValue("extractor");
});

describe("useTranslationAssets", () => {
   it("REGRESIÓN: con un idioma guardado carga su prompt y su glossary (antes quedaban vacíos)", async () => {
      const assets = useTranslationAssets({ kind: "chapters", config: { selectedLanguage: "chinese" } });
      await assets.ready;
      expect(assets.language).toBe("chinese");
      expect(assets.prompt).toBe("prompt chapters chinese");
      expect(assets.glossary).toBe("glossary chinese");
      expect(assets.promptDirty).toBe(false);
   });

   it("sin idioma guardado elige japanese y carga lo suyo", async () => {
      const config = { selectedLanguage: "" };
      const assets = useTranslationAssets({ kind: "srt", config });
      await assets.ready;
      expect(config.selectedLanguage).toBe("japanese");
      expect(assets.prompt).toBe("prompt srt japanese");
   });

   it("un idioma guardado que ya no existe vuelve al de por defecto", async () => {
      const config = { selectedLanguage: "korean" };
      const assets = useTranslationAssets({ kind: "srt", config });
      await assets.ready;
      expect(config.selectedLanguage).toBe("japanese");
   });

   it("carga el prompt extractor compartido, sea cual sea la tool", async () => {
      const assets = useTranslationAssets({ kind: "filenames", config: { selectedLanguage: "" } });
      await assets.ready;
      expect(bridge.get_shared_prompt).toHaveBeenCalledWith("work_info_extraction");
      expect(assets.workInfoPrompt).toBe("extractor");
   });

   it("editar marca sin guardar; guardar lo escribe con su tool e idioma y lo limpia", async () => {
      const assets = useTranslationAssets({ kind: "chapters", config: { selectedLanguage: "chinese" } });
      await assets.ready;

      assets.prompt = "nuevo prompt";
      assets.glossary = "nuevo glossary";
      assets.workInfoPrompt = "nuevo extractor";
      expect([assets.promptDirty, assets.glossaryDirty, assets.workInfoPromptDirty]).toEqual([true, true, true]);

      await assets.savePrompt();
      await assets.saveGlossary();
      await assets.saveWorkInfoPrompt();
      expect(bridge.save_translation_prompt).toHaveBeenCalledWith("chinese", "chapters", "nuevo prompt");
      expect(bridge.save_glossary).toHaveBeenCalledWith("chinese", "nuevo glossary");
      expect(bridge.save_shared_prompt).toHaveBeenCalledWith("work_info_extraction", "nuevo extractor");
      expect([assets.promptDirty, assets.glossaryDirty, assets.workInfoPromptDirty]).toEqual([false, false, false]);
   });

   it("cambiar de idioma lo guarda y recarga prompt y glossary, descartando lo no guardado", async () => {
      const config = { selectedLanguage: "japanese" };
      const assets = useTranslationAssets({ kind: "srt", config });
      await assets.ready;
      assets.prompt = "a medio editar";

      await assets.selectLanguage("chinese");
      expect(config.selectedLanguage).toBe("chinese");
      expect(assets.prompt).toBe("prompt srt chinese");
      expect(assets.promptDirty).toBe(false);
   });

   it("si se cambia de idioma dos veces seguidas, gana el último aunque el primero tarde más", async () => {
      const assets = useTranslationAssets({ kind: "srt", config: { selectedLanguage: "japanese" } });
      await assets.ready;

      let releaseSlow;
      bridge.get_translation_prompt.mockImplementationOnce(
         (lang, kind) => new Promise((r) => (releaseSlow = () => r(`prompt ${kind} ${lang}`))),
      );
      const slow = assets.selectLanguage("chinese");
      await assets.selectLanguage("japanese");
      releaseSlow();
      await slow;
      expect(assets.prompt).toBe("prompt srt japanese");
   });
});
