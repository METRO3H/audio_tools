import { describe, it, expect, vi, beforeEach } from "vitest";

const getConfig = vi.fn();
const getUiState = vi.fn();
vi.mock("@shared/services/bridge.svelte.js", () => ({
   bridge: { get_config: (...a) => getConfig(...a), get_ui_state: (...a) => getUiState(...a), save_ui_state: vi.fn() },
}));

const { appConfig } = await import("@shared/state/config.svelte.js");

const EMPTY_VIDEO = {
   encoders: [],
   encoder_priority: [],
   presets: {},
   default_presets: {},
   fps: [],
   resolutions: [],
   quality_range: [0, 51],
};

beforeEach(() => {
   getConfig.mockReset();
   getUiState.mockReset().mockResolvedValue({});
   localStorage.clear();
   appConfig.baseFolder = "";
   appConfig.defaultBaseFolder = "";
   appConfig.mediaExtensions = { audio: [], video: [] };
   appConfig.outputFormats = { audio: [], video: [] };
   appConfig.videoEncoding = { ...EMPTY_VIDEO };
   appConfig.transcription = { defaults: {} };
   appConfig.loaded = false;
});

describe("appConfig.init()", () => {
   it("copia la config completa del backend y marca loaded", async () => {
      const video = { ...EMPTY_VIDEO, encoders: [{ id: "nvenc", label: "NVENC" }] };
      const transcription = { model_sizes: ["small"], defaults: { model_size: "small" } };
      getConfig.mockResolvedValue({
         default_base_folder: "C:\\media",
         media_extensions: { audio: [".mp3"], video: [".mp4"] },
         output_formats: { audio: ["mp3"], video: ["mp4"] },
         video_encoding: video,
         transcription,
      });

      await appConfig.init();

      expect(getConfig).toHaveBeenCalledTimes(1);
      expect(appConfig.baseFolder).toBe("C:\\media");
      expect(appConfig.defaultBaseFolder).toBe("C:\\media");
      expect(appConfig.mediaExtensions).toEqual({ audio: [".mp3"], video: [".mp4"] });
      expect(appConfig.outputFormats).toEqual({ audio: ["mp3"], video: ["mp4"] });
      expect(appConfig.videoEncoding).toEqual(video);
      expect(appConfig.transcription).toEqual(transcription);
      expect(appConfig.loaded).toBe(true);
   });

   it("sin claves opcionales usa listas vacías y conserva los valores por defecto", async () => {
      getConfig.mockResolvedValue({ default_base_folder: "D:\\x" });

      await appConfig.init();

      expect(appConfig.mediaExtensions).toEqual({ audio: [], video: [] });
      expect(appConfig.outputFormats).toEqual({ audio: [], video: [] });
      expect(appConfig.videoEncoding).toEqual(EMPTY_VIDEO);
      expect(appConfig.transcription).toEqual({ defaults: {} });
      expect(appConfig.loaded).toBe(true);
   });

   it("si get_config falla, la excepción sube y loaded queda en false", async () => {
      getConfig.mockRejectedValue(new Error("sin backend"));
      await expect(appConfig.init()).rejects.toThrow("sin backend");
      expect(appConfig.loaded).toBe(false);
   });
});

describe("carpeta base", () => {
   it("setBaseFolder cambia solo la actual y resetBaseFolder vuelve a la del backend", async () => {
      getConfig.mockResolvedValue({ default_base_folder: "C:\\media" });
      await appConfig.init();

      appConfig.setBaseFolder("E:\\otra");
      expect(appConfig.baseFolder).toBe("E:\\otra");
      expect(appConfig.defaultBaseFolder).toBe("C:\\media");

      appConfig.resetBaseFolder();
      expect(appConfig.baseFolder).toBe("C:\\media");
   });
});

describe("appConfig.init: preferencias guardadas", () => {
   it("no marca loaded hasta tener en localStorage las preferencias de la sesión anterior", async () => {
      getConfig.mockResolvedValue({ default_base_folder: "C:/Proj" });
      let release;
      getUiState.mockReturnValue(new Promise((r) => (release = r)));

      const init = appConfig.init();
      await Promise.resolve();
      expect(appConfig.loaded).toBe(false);

      release({ merge_config: { outputFormat: "flac" } });
      await init;
      expect(appConfig.loaded).toBe(true);
      expect(JSON.parse(localStorage.getItem("merge_config"))).toEqual({ outputFormat: "flac" });
   });
});
