import { vi, describe, it, expect, beforeEach } from "vitest";

const bridge = vi.hoisted(() => ({ get_ui_state: vi.fn(), save_ui_state: vi.fn() }));
vi.mock("@shared/services/bridge.svelte.js", () => ({ bridge }));

import { persistentConfig } from "@shared/services/persistentConfig.js";

const settle = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
   localStorage.clear();
   persistentConfig._resetForTests();
   bridge.get_ui_state.mockReset().mockResolvedValue({});
   bridge.save_ui_state.mockReset().mockResolvedValue(true);
});

describe("persistentConfig", () => {
   it("al arrancar vuelca lo guardado en disco en localStorage, para que persisted() lo lea", async () => {
      bridge.get_ui_state.mockResolvedValue({ transcribe_config: { modelSize: "small" } });
      expect(await persistentConfig.loadFromBackend()).toBe(true);
      expect(persistentConfig.get("transcribe_config")).toEqual({ modelSize: "small" });
   });

   it("después de cargar, cada cambio se guarda en disco con una secuencia creciente", async () => {
      await persistentConfig.loadFromBackend();
      persistentConfig.set("merge_config", { outputFormat: "flac" });
      persistentConfig.set("merge_config", { outputFormat: "m4a" });
      await settle();
      expect(bridge.save_ui_state.mock.calls).toEqual([
         ["merge_config", { outputFormat: "flac" }, 1],
         ["merge_config", { outputFormat: "m4a" }, 2],
      ]);
      expect(persistentConfig.get("merge_config")).toEqual({ outputFormat: "m4a" });
   });

   it("no reenvía lo que no cambió (al montar, persisted() vuelve a escribir lo mismo que se cargó)", async () => {
      bridge.get_ui_state.mockResolvedValue({ merge_config: { outputFormat: "mp3" } });
      await persistentConfig.loadFromBackend();
      persistentConfig.set("merge_config", { outputFormat: "mp3" });
      await settle();
      expect(bridge.save_ui_state).not.toHaveBeenCalled();
   });

   it("si la carga inicial falla, no guarda en disco (no pisa el archivo con valores por defecto)", async () => {
      bridge.get_ui_state.mockRejectedValue(new Error("puente caído"));
      expect(await persistentConfig.loadFromBackend()).toBe(false);
      persistentConfig.set("merge_config", { outputFormat: "flac" });
      await settle();
      expect(bridge.save_ui_state).not.toHaveBeenCalled();
      expect(persistentConfig.get("merge_config")).toEqual({ outputFormat: "flac" }); // la sesión sí lo recuerda
   });

   it("si un guardado en disco falla, el mismo valor se reintenta en el próximo cambio", async () => {
      await persistentConfig.loadFromBackend();
      bridge.save_ui_state.mockRejectedValueOnce(new Error("disco lleno"));
      persistentConfig.set("merge_config", { outputFormat: "flac" });
      await settle();
      persistentConfig.set("merge_config", { outputFormat: "flac" });
      await settle();
      expect(bridge.save_ui_state).toHaveBeenCalledTimes(2);
   });

   it("antes de cargar del backend (tests, o arranque fallido) funciona solo con localStorage", () => {
      persistentConfig.set("diverge_config", { intervalMins: 7 });
      expect(JSON.parse(localStorage.getItem("diverge_config"))).toEqual({ intervalMins: 7 });
      expect(bridge.save_ui_state).not.toHaveBeenCalled();
   });
});
