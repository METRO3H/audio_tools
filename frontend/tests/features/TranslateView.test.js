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

const SUB_TOOLS = ["Subtítulos .srt", "Capítulos", "Nombres de archivo"];
const card = (title) => screen.getByRole("button", { name: new RegExp(`^${title.replace(".", "\\.")}`) });
const heading = () => screen.getByRole("heading", { level: 1 }).textContent.trim();

async function mount() {
   render(TranslateView, { goHome: vi.fn() });
   await flush();
}

async function chooseLocal() {
   await fireEvent.click(screen.getByRole("button", { name: /Traducir en esta PC/ }));
   await flush();
}

describe("TranslateView", () => {
   beforeEach(() => {
      localStorage.clear();
      bridge.list_prompt_languages.mockResolvedValue([]);
      bridge.list_translation_models.mockResolvedValue([]);
      bridge.check_remote_translation_server.mockResolvedValue({ found: false });
   });
   afterEach(() => {
      cleanup();
      vi.clearAllMocks();
   });

   it("primero pregunta dónde se ejecuta; después muestra el menú", async () => {
      await mount();
      expect(screen.queryByRole("list")).toBeNull();
      expect(screen.getByRole("button", { name: /Traducir en esta PC/ })).toBeTruthy();

      await chooseLocal();
      const titles = [...screen.getByRole("list").querySelectorAll("li button")].map((b) =>
         b.querySelector("span.font-semibold").textContent.trim(),
      );
      expect(titles).toEqual(SUB_TOOLS);
   });

   it.each(SUB_TOOLS)("%s abre su formulario sin volver a preguntar el modo", async (title) => {
      await mount();
      await chooseLocal();
      await fireEvent.click(card(title));
      await flush();
      expect(heading()).toBe(title);
      expect(screen.queryByRole("button", { name: /Traducir en esta PC/ })).toBeNull();
      expect(screen.getByRole("button", { name: "← Translate" })).toBeTruthy();
   });

   it("el modo elegido vale para las tres: al volver al menú y entrar a otra, sigue siendo el mismo", async () => {
      await mount();
      await chooseLocal();
      await fireEvent.click(card("Capítulos"));
      await flush();
      await fireEvent.click(screen.getByRole("button", { name: "← Translate" }));
      await flush();
      await fireEvent.click(card("Nombres de archivo"));
      await flush();
      expect(heading()).toBe("Nombres de archivo");
   });

   it("cambiar el modo desde una tool lo vuelve a preguntar sin perder la tool", async () => {
      await mount();
      await chooseLocal();
      await fireEvent.click(card("Capítulos"));
      await flush();
      await fireEvent.click(screen.getByRole("button", { name: /Cambiar modo/ }));
      await flush();
      await chooseLocal();
      expect(heading()).toBe("Capítulos");
   });
});
