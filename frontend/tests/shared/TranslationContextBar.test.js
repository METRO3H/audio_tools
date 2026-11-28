import { render, screen, cleanup, fireEvent } from "@testing-library/svelte";
import { tick } from "svelte";
import { vi, describe, it, expect, afterEach } from "vitest";

import TranslationContextBar from "@shared/components/TranslationContextBar.svelte";

afterEach(cleanup);

/** Un `assets` de mentira con la forma de useTranslationAssets. */
function fakeAssets(overrides = {}) {
   return {
      languages: ["chinese", "japanese"],
      language: "japanese",
      prompt: "",
      promptDirty: false,
      glossary: "",
      glossaryDirty: false,
      workInfoPrompt: "extractor",
      workInfoPromptDirty: false,
      selectLanguage: vi.fn(),
      savePrompt: vi.fn(),
      saveGlossary: vi.fn(),
      saveWorkInfoPrompt: vi.fn(),
      ...overrides,
   };
}

describe("TranslationContextBar", () => {
   it("muestra el idioma de origen como un dropdown y cambiarlo avisa", async () => {
      const assets = fakeAssets();
      render(TranslationContextBar, { assets });
      const select = screen.getByLabelText("Idioma de origen");
      expect(select.value).toBe("japanese");
      expect([...select.options].map((o) => o.textContent)).toEqual(["Chinese", "Japanese"]);

      await fireEvent.change(select, { target: { value: "chinese" } });
      expect(assets.selectLanguage).toHaveBeenCalledWith("chinese");
   });

   it("marca el prompt y el glossary sin guardar", () => {
      render(TranslationContextBar, { assets: fakeAssets({ promptDirty: true }) });
      expect(screen.getByRole("button", { name: /^Prompt/ }).textContent).toContain("●");
      expect(screen.getByRole("button", { name: /^Glossary/ }).textContent).not.toContain("●");
   });

   it("Info sin título (capítulos, nombres) también ofrece el prompt extractor compartido", async () => {
      render(TranslationContextBar, { assets: fakeAssets() });
      await fireEvent.click(screen.getByRole("button", { name: /^Info/ }));
      await tick();
      expect(screen.getByRole("dialog", { name: "Info del publisher" })).toBeTruthy();
      expect(screen.queryByLabelText("Título original")).toBeNull();

      await fireEvent.click(screen.getByRole("tab", { name: /Prompt extractor/ }));
      await tick();
      expect(screen.getByLabelText("Prompt extractor de work info").value).toBe("extractor");
   });

   it("con withTitle (.srt) el modal pide el título y el botón se marca al completarlo", async () => {
      render(TranslationContextBar, { assets: fakeAssets(), withTitle: true, title: "Obra X" });
      const info = screen.getByRole("button", { name: /^Título\/info/ });
      expect(info.textContent).toContain("✓");
      await fireEvent.click(info);
      await tick();
      expect(screen.getByLabelText("Título original").value).toBe("Obra X");
   });
});
