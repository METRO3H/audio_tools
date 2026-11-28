import { describe, it, expect, beforeEach } from "vitest";
import catalog from "./pipelineCatalog.json";
import { TRANSCRIBE_CAPS } from "./transcribeCaps.js";
import { VIDEO_CAPS } from "./pipelineFixtures.js";
import {
   forEditing,
   forSaving,
   formatRunTime,
   initialUi,
   moveStep,
   needsRunParams,
   newSource,
   newStep,
   paramsFromUi,
   producersFor,
   relativeFolder,
   removeNode,
   runSeconds,
   stepSeconds,
   summarize,
   uiFromParams,
   uniqueId,
} from "@pipeline/pipelineTools.js";

const CAPS = { transcription: TRANSCRIBE_CAPS, videoEncoding: VIDEO_CAPS };
const TOOLS = Object.fromEntries(catalog.tools.map((t) => [t.id, t]));
const asmr = () => forEditing(catalog.default_template);

beforeEach(() => localStorage.clear());

describe("pipelineTools: ajustes ↔ parámetros", () => {
   it("la plantilla de referencia (sin ui) se edita y vuelve a dar los mismos parámetros", () => {
      const t = asmr();
      const saved = forSaving(t, CAPS);
      for (const [i, step] of catalog.default_template.steps.entries()) {
         expect(saved.steps[i].params, step.tool).toEqual(
            step.tool === "transcribe" ? { ...step.params, output_subfolder: null } : step.params,
         );
      }
   });

   it("Transcribe usa los mismos valores efectivos que la tool (lo guardado que no sirve cae al defecto)", () => {
      const params = paramsFromUi("transcribe", { ...initialUi("transcribe"), device: "cpu", computeType: "float16", beamSize: 99 }, CAPS);
      expect(params).toMatchObject({ device: "cpu", compute_type: "float32", beam_size: 5, initial_prompt: "prompt de config" });
   });

   it("Audio→Video sin encoder elegido guarda null (el mejor, al ejecutar) y respeta uno elegido", () => {
      expect(paramsFromUi("audio_to_video", initialUi("audio_to_video"), CAPS)).toMatchObject({ encoder: null, preset: null });
      const nvidia = paramsFromUi("audio_to_video", { ...initialUi("audio_to_video"), encoder: "nvidia", preset: "p6" }, CAPS);
      expect(nvidia).toMatchObject({ encoder: "nvidia", preset: "p6" });
      const badPreset = paramsFromUi("audio_to_video", { ...initialUi("audio_to_video"), encoder: "nvidia", preset: "slow" }, CAPS);
      expect(badPreset.preset).toBe("p4");
   });

   it("Translate pasa modelo, idioma y subcarpeta; una subcarpeta vacía es english", () => {
      const ui = uiFromParams("translate", { model: "m.gguf", source_language: "chinese", output_subfolder: " ", n_ctx: 8192 });
      expect(paramsFromUi("translate", ui, CAPS)).toEqual({
         source_language: "chinese", output_subfolder: "english", model: "m.gguf", n_gpu_layers: 20, n_ctx: 8192, temperature: 0.3,
      });
   });

   it("un paso nuevo copia lo último que se usó en la tool, sin enlazarlo", () => {
      localStorage.setItem("transcribe_config", JSON.stringify({ modelSize: "small", language: "zh", basura: 1 }));
      localStorage.setItem("translate_srt_local_config", JSON.stringify({ selectedModel: "x.gguf", nCtx: 2048 }));
      // `outputSubfolder` es de cuando la tool escribía una copia: ya no se usa.
      localStorage.setItem("embed_subtitles_config", JSON.stringify({ language: "spa", outputSubfolder: "subtitled" }));
      const ui = initialUi("transcribe");
      expect(ui).toMatchObject({ modelSize: "small", language: "zh" });
      expect(ui).not.toHaveProperty("basura");
      expect(initialUi("translate").settings).toMatchObject({ selectedModel: "x.gguf", nCtx: 2048, temperature: 0.3 });
      expect(initialUi("embed_subtitles")).toEqual({ language: "spa" });
      ui.modelSize = "tiny";
      expect(JSON.parse(localStorage.getItem("transcribe_config")).modelSize).toBe("small");
   });

   it("un valor guardado de otro tipo se ignora", () => {
      localStorage.setItem("optimize_image_config", JSON.stringify({ maxKb: "mucho" }));
      expect(initialUi("optimize_image")).toEqual({ maxKb: 200 });
   });

   it("resume cada paso en una línea", () => {
      expect(summarize("optimize_image", { max_kb: 300 })).toBe("≤ 300 kb");
      expect(summarize("translate", { model: "", source_language: "japanese" })).toBe("sin modelo · japanese · → english");
      expect(summarize("audio_to_video", { encoder: null, fps: 1, crf: 23 })).toBe("imagen fija · mejor encoder · 1 fps");
      expect(summarize("audio_to_video", { encoder: "nvidia", fps: 30, background_mode: "slideshow", slide_seconds: 20 })).toBe(
         "slideshow 20 s/imagen · nvidia · 30 fps",
      );
   });
});

describe("pipelineTools: estructura", () => {
   it("uniqueId da ids válidos y únicos", () => {
      expect(uniqueId("Mi Pipeline ñandú!", new Set())).toBe("mi-pipeline-nandu");
      expect(uniqueId("x", new Set(["x", "x-2"]))).toBe("x-3");
      expect(uniqueId("***", new Set())).toBe("x");
   });

   it("las conexiones posibles son fuentes del tipo y pasos ANTERIORES con esa salida", () => {
      const t = asmr();
      const embedIndex = t.steps.findIndex((s) => s.tool === "embed_subtitles");
      const subtitlePort = TOOLS.embed_subtitles.inputs.find((p) => p.name === "subtitle");
      const options = producersFor(t, embedIndex, subtitlePort, TOOLS).map((o) => o.value);
      expect(options).toEqual(["step:transcribir", "step:traducir"]);
      const audioPort = TOOLS.transcribe.inputs[0];
      expect(producersFor(t, 0, audioPort, TOOLS).map((o) => o.value)).toEqual(["source:voz", "source:final"]);
   });

   it("mover un paso quita las conexiones a pasos que quedan después", () => {
      const t = moveStep(asmr(), 0, 1); // traducir queda antes que transcribir
      expect(t.steps[0].id).toBe("traducir");
      expect(t.steps[0].inputs).toEqual({});
      expect(moveStep(t, 0, -1)).toBe(t); // fuera de rango: sin cambios
   });

   it("quitar una fuente o un paso desconecta lo que dependía de él", () => {
      let t = removeNode(asmr(), "source", "imagenes");
      expect(t.steps.find((s) => s.id === "video").inputs).toEqual({ audio: "source:final" });
      t = removeNode(t, "step", "traducir");
      expect(t.steps.find((s) => s.id === "subtitulos").inputs).toEqual({ video: "step:video" });
   });

   it("fuentes y pasos nuevos llevan ids únicos y valores iniciales", () => {
      const t = asmr();
      const s = newSource(t, "subtitle");
      expect(s).toMatchObject({ kind: "subtitle", rule: "folder", folder: "transcriptions/english" });
      const step = newStep(t, "transcribe");
      expect(step.id).toBe("transcribe");
      expect(step).toMatchObject({ target: "local", on_existing: "skip", inputs: {} });
      expect(newStep({ ...t, steps: [...t.steps, step] }, "transcribe").id).toBe("transcribe-2");
   });

   it("forSaving limpia la carpeta de fuentes sin regla de carpeta y las entradas vacías", () => {
      const t = asmr();
      t.sources[0].folder = "basura";
      t.steps[0].inputs.audio = "";
      const saved = forSaving(t, CAPS);
      expect(saved.sources[0]).not.toHaveProperty("folder");
      expect(saved.steps[0].inputs).toEqual({});
   });

   it("needsRunParams solo con Translate", () => {
      expect(needsRunParams(asmr())).toBe(true);
      expect(needsRunParams(removeNode(asmr(), "step", "traducir"))).toBe(false);
   });
});

describe("pipelineTools: tiempos de una ejecución", () => {
   it("stepSeconds: terminado mide inicio→fin; en curso, hasta ahora; sin arrancar, null", () => {
      expect(stepSeconds({ state: "ok", started_at: 100, finished_at: 172.4 }, 999)).toBeCloseTo(72.4);
      expect(stepSeconds({ state: "running", started_at: 100, finished_at: null }, 130)).toBe(30);
      expect(stepSeconds({ state: "pending", started_at: null, finished_at: null }, 130)).toBeNull();
      // Bloqueado sin haber arrancado, o un "en curso" sin fin guardado que ya no corre.
      expect(stepSeconds({ state: "blocked", started_at: null, finished_at: 120 }, 130)).toBeNull();
      expect(stepSeconds({ state: "failed", started_at: 100, finished_at: null }, 130)).toBeNull();
      // Relojes desparejos: nunca negativo.
      expect(stepSeconds({ state: "running", started_at: 140, finished_at: null }, 130)).toBe(0);
   });

   it("runSeconds suma los pasos que arrancaron (la espera entre corridas no cuenta)", () => {
      const run = {
         steps: [
            { state: "ok", started_at: 100, finished_at: 160 },
            { state: "pending", started_at: null, finished_at: null },
            { state: "running", started_at: 5000, finished_at: null },
         ],
      };
      expect(runSeconds(run, 5010)).toBe(70);
      expect(runSeconds({ steps: [{ state: "pending", started_at: null }] }, 1)).toBeNull();
      expect(runSeconds(null, 1)).toBeNull();
   });

   it("formatRunTime", () => {
      expect(formatRunTime(0)).toBe("0s");
      expect(formatRunTime(8.4)).toBe("8s");
      expect(formatRunTime(185)).toBe("3m 05s");
      expect(formatRunTime(3725)).toBe("1h 02m");
   });
});

describe("pipelineTools: carpetas de las fuentes", () => {
   it("una fuente de subtítulos nueva apunta a transcriptions/english; otras con carpeta, vacías", () => {
      const t = { sources: [], steps: [] };
      expect(newSource(t, "subtitle")).toMatchObject({ rule: "folder", folder: "transcriptions/english" });
      expect(newSource(t, "audio").folder).toBeUndefined();
   });

   it("relativeFolder: dentro de la base, sin importar barras ni mayúsculas", () => {
      expect(relativeFolder("C:/Obra", "C:\\obra\\subs\\es\\")).toEqual({ folder: "subs/es" });
      expect(relativeFolder("C:\\Obra\\", "C:/Obra/transcriptions/english")).toEqual({ folder: "transcriptions/english" });
   });

   it("relativeFolder: rechaza la base misma, lo de afuera y que no haya base", () => {
      expect(relativeFolder("C:/Obra", "C:/Obra").error).toContain("Esa es la carpeta base");
      expect(relativeFolder("C:/Obra", "C:/Obra2/x").error).toContain("dentro de la carpeta base");
      expect(relativeFolder("", "C:/Obra/x").error).toContain("Elige primero una carpeta base");
   });
});
