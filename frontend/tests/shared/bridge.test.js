// Módulo REAL del puente (el resto de la suite lo reemplaza con vi.mock).
// El estado del módulo (_api) persiste entre tests de este archivo: el orden importa.
import { describe, it, expect, vi, afterAll } from "vitest";
import { bridge, bridgeReady } from "@shared/services/bridge.svelte.js";

afterAll(() => {
   delete window.pywebview;
});

describe("bridge (módulo real)", () => {
   it("antes de pywebviewready no está listo y llamar lanza un error que nombra el método", () => {
      expect(bridgeReady.value).toBe(false);
      expect(() => bridge.get_config()).toThrow(/pywebview no está listo/);
      expect(() => bridge.get_config()).toThrow(/"get_config"/);
   });

   it("con pywebviewready queda listo y delega con todos los argumentos", async () => {
      const pick_files = vi.fn(async (...args) => ({ args }));
      window.pywebview = { api: { pick_files } };
      window.dispatchEvent(new Event("pywebviewready"));

      expect(bridgeReady.value).toBe(true);
      const result = await bridge.pick_files(["*.srt"], "C:\\base", "subtitles");
      expect(pick_files).toHaveBeenCalledWith(["*.srt"], "C:\\base", "subtitles");
      expect(result).toEqual({ args: [["*.srt"], "C:\\base", "subtitles"] });
   });

   it("devuelve lo que devuelve la API (también sin argumentos)", () => {
      window.pywebview.api.cancel = vi.fn(() => "ok");
      expect(bridge.cancel()).toBe("ok");
      expect(window.pywebview.api.cancel).toHaveBeenCalledWith();
   });
});
