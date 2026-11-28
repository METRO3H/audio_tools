import { render, screen, cleanup, fireEvent } from "@testing-library/svelte";
import { tick } from "svelte";
import { vi, describe, it, expect, beforeEach, afterEach } from "vitest";

const bridge = vi.hoisted(() => {
   const fns = {};
   return new Proxy(fns, { get: (target, key) => (target[key] ??= vi.fn()) });
});
vi.mock("@shared/services/bridge.svelte.js", () => ({ bridge }));

import EmbedSubtitlesView from "@embed-subtitles/EmbedSubtitlesView.svelte";
import { appConfig } from "@shared/state/config.svelte.js";
import { progress } from "@shared/state/progress.svelte.js";

const V = (n) => `C:/Proj/videos/${n}.mp4`;
const S = (n) => `C:/Proj/transcriptions/english/${n}.srt`;
const PAIRS = [{ video: V("ep1"), subtitle: S("ep1") }, { video: V("ep2"), subtitle: S("ep2") }];

const flush = async () => {
   for (let i = 0; i < 3; i++) {
      await tick();
      await Promise.resolve();
   }
};
const settle = async (ms = 250) => {
   await vi.advanceTimersByTimeAsync(ms);
   await flush();
};

function planFor(options) {
   return {
      output_dir: "C:/Proj/videos",
      language: options.language,
      files: options.pairs.map((p, i) => ({
         index: i, name: p.video.split("/").pop(), path: p.video, subtitle: p.subtitle,
         duration: 60, output: p.video, output_name: p.video.split("/").pop(),
      })),
      total_duration: 60 * options.pairs.length,
   };
}

const runButton = () => screen.getByRole("button", { name: "Incrustar subtítulos" });

async function mount() {
   cleanup();
   render(EmbedSubtitlesView, { props: { goHome: vi.fn() } });
   await flush();
}

async function chooseFolder(result = { pairs: PAIRS, unmatched_videos: [], unmatched_subtitles: [], error: null }) {
   bridge.pick_folder.mockResolvedValue("C:/Proj");
   bridge.scan_embed_subtitles.mockResolvedValue(result);
   await fireEvent.click(screen.getByText("C:/Proj").closest("button"));
   await flush();
}

beforeEach(async () => {
   vi.useFakeTimers();
   localStorage.clear();
   progress.reset();
   vi.resetAllMocks();
   appConfig.baseFolder = "C:/Proj";
   appConfig.mediaExtensions = { audio: [".mp3"], video: [".mp4", ".mkv"] };
   bridge.get_file_info.mockImplementation(async (p) => ({ name: p, size_mb: 3, duration_seconds: 60 }));
   bridge.plan_embed_subtitles.mockImplementation(async (o) => planFor(o));
   await mount();
});
afterEach(() => {
   cleanup();
   vi.useRealTimers();
});

describe("EmbedSubtitlesView", () => {
   it("al elegir la carpeta empareja con transcriptions/english y lista los pares", async () => {
      await chooseFolder();
      expect(bridge.scan_embed_subtitles).toHaveBeenCalledWith("C:/Proj", "english");
      expect(screen.getByText("ep1.mp4")).toBeTruthy();
      expect(screen.getByTestId("embed-hint").textContent).toBe("✓ 2 video(s) con subtítulo en transcriptions/english");
   });

   it("avisa de los videos sin subtítulo y de los subtítulos sin video", async () => {
      await chooseFolder({ pairs: [PAIRS[0]], unmatched_videos: [V("ep3")], unmatched_subtitles: [S("x")], error: null });
      const line = screen.getByText("Sin subtítulo: ep3.mp4 · Subtítulos sin video: x.srt");
      expect(line.title).toBe(line.textContent); // truncada en pantalla, completa en el title
   });

   it("la línea de lo que quedó sin pareja existe siempre (vacía): al llenarse no empuja las opciones", async () => {
      const before = screen.getByTestId("embed-unpaired");
      expect(before.textContent.trim()).toBe("");
      expect(before.className).toContain("min-h-4");
      await chooseFolder({ pairs: [PAIRS[0]], unmatched_videos: [V("ep3")], unmatched_subtitles: [], error: null });
      expect(screen.getByTestId("embed-unpaired")).toBe(before); // el mismo nodo, ahora con texto
      expect(before.textContent).toBe("Sin subtítulo: ep3.mp4");
   });

   it("un error del escaneo se muestra en amarillo y deja la lista vacía", async () => {
      await chooseFolder({ pairs: [], unmatched_videos: [], unmatched_subtitles: [], error: "No existe la carpeta ./videos" });
      const hint = screen.getByTestId("embed-hint");
      expect(hint.textContent).toBe("⚠ No existe la carpeta ./videos");
      expect(hint.className).toContain("text-yellow-400");
      expect(runButton().disabled).toBe(true);
   });

   it("cambiar la carpeta de subtítulos vuelve a buscar en esa carpeta y la recuerda", async () => {
      await chooseFolder();
      const input = screen.getByLabelText("Carpeta de subtítulos");
      await fireEvent.input(input, { target: { value: "spanish" } });
      await fireEvent.change(input);
      await flush();
      expect(bridge.scan_embed_subtitles).toHaveBeenLastCalledWith("C:/Proj", "spanish");
      expect(JSON.parse(localStorage.getItem("embed_subtitles_config")).subtitleSubfolder).toBe("spanish");
   });

   it("pide el plan con los pares, el idioma y las duraciones (sin carpeta de salida)", async () => {
      await chooseFolder();
      await settle();
      expect(bridge.plan_embed_subtitles).toHaveBeenLastCalledWith({
         base_folder: "C:/Proj",
         pairs: PAIRS,
         language: "eng",
         durations: [60, 60],
      });
      expect(runButton().disabled).toBe(false);
      expect(screen.queryByLabelText("Subcarpeta de salida")).toBeNull();
      expect(screen.getByText(/La pista se agrega al propio video/)).toBeTruthy();

      await fireEvent.change(screen.getByLabelText("Idioma de la pista"), { target: { value: "spa" } });
      await settle();
      expect(bridge.plan_embed_subtitles.mock.calls.at(-1)[0]).toMatchObject({ language: "spa" });
   });

   it("una subcarpeta guardada por la versión anterior no se envía", async () => {
      localStorage.setItem("embed_subtitles_config", JSON.stringify({ subtitleSubfolder: "english", language: "eng", outputSubfolder: "subtitled" }));
      await mount();
      await chooseFolder();
      await settle();
      expect(bridge.plan_embed_subtitles.mock.calls.at(-1)[0]).not.toHaveProperty("output_subfolder");
   });

   it("quitar un par lo saca del plan", async () => {
      await chooseFolder();
      await settle();
      await fireEvent.click(screen.getByRole("button", { name: "Quitar ep1.mp4" }));
      await settle();
      expect(bridge.plan_embed_subtitles.mock.calls.at(-1)[0].pairs).toEqual([PAIRS[1]]);
   });

   it("la selección manual pide videos y subtítulos y los empareja en el backend", async () => {
      bridge.pick_files.mockResolvedValueOnce([V("a")]).mockResolvedValueOnce([S("a")]);
      bridge.pair_embed_subtitles.mockResolvedValue({ pairs: [{ video: V("a"), subtitle: S("a") }], unmatched_videos: [], unmatched_subtitles: [] });
      await fireEvent.click(screen.getByRole("button", { name: "Seleccionar manualmente" }));
      await flush();
      expect(bridge.pick_files.mock.calls[1][0]).toEqual(["*.srt", "*.vtt"]);
      expect(bridge.pair_embed_subtitles).toHaveBeenCalledWith([V("a")], [S("a")]);
      expect(screen.getByText("a.mp4")).toBeTruthy();
   });

   it("un error del plan se muestra y bloquea la ejecución", async () => {
      bridge.plan_embed_subtitles.mockResolvedValue({ error: "«ep1.mp4» y «ep1.mkv» darían el mismo video" });
      await chooseFolder();
      await settle();
      expect(screen.getByRole("alert").textContent).toContain("darían el mismo video");
      expect(runButton().disabled).toBe(true);
   });

   it("ejecuta con las opciones del plan y un job_id", async () => {
      await chooseFolder();
      await settle();
      await fireEvent.click(runButton());
      await flush();
      const sent = bridge.run_embed_subtitles.mock.calls[0][0];
      expect(sent).toMatchObject({ pairs: PAIRS, language: "eng" });
      expect(sent.job_id).toBe(progress.jobId);
   });
});
