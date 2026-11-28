import { render, screen, cleanup, fireEvent, within } from "@testing-library/svelte";
import { tick } from "svelte";
import { vi, describe, it, expect, beforeEach, afterEach } from "vitest";

// Bridge falso: cualquier método sin configurar es un vi.fn() que devuelve undefined.
const bridge = vi.hoisted(() => {
   const fns = {};
   return new Proxy(fns, { get: (target, key) => (target[key] ??= vi.fn()) });
});
vi.mock("@shared/services/bridge.svelte.js", () => ({ bridge }));

import HomeView from "@home/HomeView.svelte";
import { appConfig } from "@shared/state/config.svelte.js";

// Las vistas a las que navega App.svelte; cada fila tiene que mandar exactamente este id.
const VIEWS = {
   Merge: "merge",
   Diverge: "diverge",
   "Audio → Video": "audio_to_video",
   "Optimizar imagen": "optimize_image",
   "Incrustar subtítulos": "embed_subtitles",
   Pipeline: "pipeline",
   Transcribe: "transcribe",
   Translate: "translate",
};

function toolNames(group) {
   return within(group)
      .getAllByRole("button")
      .map((b) => b.querySelector("span.font-semibold").textContent.trim());
}

describe("HomeView", () => {
   beforeEach(() => {
      appConfig.baseFolder = "";
   });
   afterEach(() => {
      cleanup();
      vi.clearAllMocks();
   });

   it("agrupa las herramientas en audio/video y modelos locales", () => {
      render(HomeView, { navigate: vi.fn() });

      const media = screen.getByRole("region", { name: "Audio y video" });
      const models = screen.getByRole("region", { name: "Transcripción y traducción" });

      expect(toolNames(media)).toEqual(["Merge", "Diverge", "Audio → Video"]);
      expect(toolNames(models)).toEqual(["Transcribe", "Translate"]);
      const image = screen.getByRole("region", { name: "Imagen y subtítulos" });
      expect(toolNames(image)).toEqual(["Optimizar imagen", "Incrustar subtítulos"]);
   });

   it("el Pipeline va arriba del todo, antes que las tools sueltas", () => {
      render(HomeView, { navigate: vi.fn() });
      const titles = screen.getAllByRole("region").map((r) => r.getAttribute("aria-labelledby") && within(r).getByRole("heading").textContent.trim());
      expect(titles).toEqual(["Automatización", "Audio y video", "Imagen y subtítulos", "Transcripción y traducción"]);
   });

   it("cada grupo es una grilla con una columna por herramienta: ninguna card queda sola en su fila", () => {
      render(HomeView, { navigate: vi.fn() });
      for (const name of ["Audio y video", "Imagen y subtítulos", "Transcripción y traducción", "Automatización"]) {
         const list = within(screen.getByRole("region", { name })).getByRole("list");
         const tools = within(list).getAllByRole("button").length;
         expect(list.className).toContain("grid");
         expect(list.className).toContain(`sm:grid-cols-${tools}`);
      }
   });

   it.each(Object.entries(VIEWS))("la fila %s navega a la vista %s", async (title, view) => {
      const navigate = vi.fn();
      render(HomeView, { navigate });

      const row = screen
         .getAllByRole("button")
         .find((b) => b.querySelector("span.font-semibold")?.textContent.trim() === title);
      await fireEvent.click(row);

      expect(navigate).toHaveBeenCalledExactlyOnceWith(view);
   });

   it("el emoji no forma parte del nombre accesible de la fila", () => {
      render(HomeView, { navigate: vi.fn() });
      // El nombre empieza por el título: si el emoji contara, empezaría por "🔗".
      const merge = screen.getByRole("button", { name: /^Merge Une varios audios/ });
      const hidden = [...merge.querySelectorAll("[aria-hidden='true']")].map((e) => e.textContent.trim());
      expect(hidden).toContain("🔗");
   });

   it("muestra la carpeta base y la cambia al elegir una", async () => {
      bridge.pick_folder.mockResolvedValue("D:/Audio/Libros");
      render(HomeView, { navigate: vi.fn() });

      const button = screen.getByRole("button", { name: /Carpeta base/ });
      expect(button.textContent).toContain("Sin seleccionar");

      await fireEvent.click(button);
      await tick();
      await Promise.resolve();
      await tick();

      expect(appConfig.baseFolder).toBe("D:/Audio/Libros");
      expect(button.textContent).toContain("D:/Audio/Libros");
   });

   it("cancelar el selector de carpeta no borra la elegida", async () => {
      appConfig.baseFolder = "D:/Audio";
      bridge.pick_folder.mockResolvedValue(null);
      render(HomeView, { navigate: vi.fn() });

      await fireEvent.click(screen.getByRole("button", { name: /Carpeta base/ }));
      await tick();

      expect(appConfig.baseFolder).toBe("D:/Audio");
   });
});
