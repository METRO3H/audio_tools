import { render, screen, cleanup, fireEvent } from "@testing-library/svelte";
import { tick } from "svelte";
import { vi, describe, it, expect, beforeEach, afterEach } from "vitest";

// Bridge falso: cualquier método sin configurar es un vi.fn() que devuelve undefined.
const bridge = vi.hoisted(() => {
   const fns = {};
   return new Proxy(fns, { get: (target, key) => (target[key] ??= vi.fn()) });
});
vi.mock("@shared/services/bridge.svelte.js", () => ({ bridge }));

import TranslateView from "@translate/TranslateView.svelte";

const flush = async () => {
   await tick();
   await Promise.resolve();
   await tick();
};

// Cada sub-tool abre primero su pantalla de "dónde se ejecuta", titulada con su nombre.
const SUB_TOOLS = [
   ["Subtítulos .srt", "Translate"],
   ["Capítulos", "Translate — Chapters"],
   ["Nombres de archivo", "Translate — Nombres de archivo"],
];

describe("TranslateView: menú", () => {
   beforeEach(() => {
      localStorage.clear();
      bridge.list_prompt_languages.mockResolvedValue([]);
      bridge.get_shared_prompt.mockResolvedValue("");
   });
   afterEach(() => {
      cleanup();
      vi.clearAllMocks();
   });

   it("ofrece las tres traducciones como filas", () => {
      render(TranslateView, { goHome: vi.fn() });
      const rows = screen.getByRole("list").querySelectorAll("li button");
      expect([...rows].map((b) => b.querySelector("span.font-semibold").textContent.trim())).toEqual(
         SUB_TOOLS.map(([title]) => title),
      );
   });

   it.each(SUB_TOOLS)("la fila %s abre su herramienta", async (title, heading) => {
      render(TranslateView, { goHome: vi.fn() });
      await fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${title.replace(".", "\\.")}`) }));
      await flush();
      expect(screen.queryByRole("list")).toBeNull();
      expect(screen.getByRole("heading", { level: 1 }).textContent.trim()).toBe(heading);
   });
});
