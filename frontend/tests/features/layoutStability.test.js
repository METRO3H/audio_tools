/**
 * Estabilidad del layout al cargar (layout shifts).
 *
 * jsdom no calcula posiciones, así que no se mide el salto en sí (eso se midió en el navegador): se
 * comprueban las reglas que lo evitan.
 *   1. Lo que aparece al cargar va en una línea o caja RESERVADA que existe desde el principio (el
 *      mismo nodo antes y después).
 *   2. Lo que puede no aplicar se deshabilita o se oculta con `invisible`, no se quita del DOM.
 *   3. Lo que llega con el plan (avisos, errores) va DESPUÉS del botón de ejecutar.
 */
import { render, screen, cleanup, fireEvent } from "@testing-library/svelte";
import { tick } from "svelte";
import { vi, describe, it, expect, beforeEach, afterEach } from "vitest";

const bridge = vi.hoisted(() => {
   const fns = {};
   return new Proxy(fns, { get: (target, key) => (target[key] ??= vi.fn()) });
});
vi.mock("@shared/services/bridge.svelte.js", () => ({ bridge }));

import ExecutionModeGate from "@shared/components/ExecutionModeGate.svelte";
import { useExecutionTarget } from "@shared/state/useExecutionTarget.svelte.js";
import DivergeView from "@diverge/DivergeView.svelte";
import MergeView from "@merge/MergeView.svelte";
import AudioToVideoView from "@audio-to-video/AudioToVideoView.svelte";
import TranslateView from "@translate/TranslateView.svelte";
import PipelineLaunch from "@pipeline/PipelineLaunch.svelte";
import PipelineHome from "@pipeline/PipelineHome.svelte";
import { forEditing } from "@pipeline/pipelineTools.js";
import { appConfig } from "@shared/state/config.svelte.js";
import { progress } from "@shared/state/progress.svelte.js";
import { TRANSCRIBE_CAPS } from "./transcribeCaps.js";
import { CATALOG, TOOLS, VIDEO_CAPS } from "./pipelineFixtures.js";

const flush = async () => {
   for (let i = 0; i < 4; i++) {
      await tick();
      await Promise.resolve();
   }
};
const settle = async (ms = 400) => {
   await vi.advanceTimersByTimeAsync(ms);
   await flush();
};
/** Una promesa que se resuelve a mano: simula un backend que tarda. */
function pending() {
   let resolve;
   const promise = new Promise((r) => (resolve = r));
   return { promise, resolve };
}
const isAfter = (a, b) => !!(b.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING);

beforeEach(() => {
   vi.useFakeTimers();
   localStorage.clear();
   vi.resetAllMocks();
   progress.reset();
   appConfig.baseFolder = "C:/Obra";
   appConfig.mediaExtensions = { audio: [".mp3"], video: [".mp4"] };
   appConfig.outputFormats = { audio: ["mp3"], video: ["mp4"] };
   appConfig.transcription = TRANSCRIBE_CAPS;
   appConfig.videoEncoding = VIDEO_CAPS;
});
afterEach(() => {
   cleanup();
   vi.useRealTimers();
});

describe("Elegir local/remoto", () => {
   function mount(check) {
      const target = useExecutionTarget({ check });
      render(ExecutionModeGate, {
         props: {
            title: "Transcribe", goHome: vi.fn(), target,
            remoteTitle: "Transcribir en remoto", remoteDescription: "Usa el mediador.",
            localTitle: "Transcribir en esta PC", localDescription: "Local.",
         },
      });
   }

   it("mientras busca, el contenido de la tarjeta sigue ahí (invisible) y el spinner va encima", async () => {
      const slow = pending();
      mount(() => slow.promise);
      await fireEvent.click(screen.getByRole("button", { name: /Transcribir en remoto/ }));
      await flush();
      expect(screen.getByText("Buscando mediador en la red...")).toBeTruthy();
      expect(screen.getByText("Usa el mediador.").className).toContain("invisible");
      slow.resolve({ found: false });
      await flush();
      expect(screen.getByText("Usa el mediador.").className).not.toContain("invisible");
   });

   it("el error va fuera del flujo (posición absoluta): las tarjetas centradas no se mueven", async () => {
      mount(vi.fn().mockResolvedValue({ found: false }));
      await fireEvent.click(screen.getByRole("button", { name: /Transcribir en remoto/ }));
      await flush();
      expect(screen.getByRole("alert").className).toContain("absolute");
   });
});

describe("Diverge", () => {
   it("sin archivo, el intervalo ya está (deshabilitado) y la línea del aviso está reservada", async () => {
      render(DivergeView, { props: { goHome: vi.fn() } });
      await flush();
      const interval = screen.getByLabelText("Intervalo (minutos)");
      expect(interval.disabled).toBe(true);
      const notice = screen.getByRole("group", { name: "Modo de segmentación" }).parentElement.querySelector("span.min-h-4");
      expect(notice).toBeTruthy();
      expect(notice.textContent.trim()).toBe("");
   });

   it("al cargar un archivo sin capítulos el aviso llena la línea reservada y el intervalo se habilita", async () => {
      bridge.pick_folder.mockResolvedValue("C:/Obra");
      bridge.get_file_for_diverge.mockResolvedValue({ name: "obra.mp3", size_mb: 50, duration_seconds: 3600, path: "C:/Obra/audios/obra.mp3" });
      bridge.get_chapters_for_file.mockResolvedValue([]);
      render(DivergeView, { props: { goHome: vi.fn() } });
      await flush();
      const notice = screen.getByRole("group", { name: "Modo de segmentación" }).parentElement.querySelector("span.min-h-4");
      await fireEvent.click(screen.getByText("C:/Obra").closest("button"));
      await flush();
      expect(notice.isConnected).toBe(true);
      expect(notice.textContent).toContain("no tiene capítulos");
      expect(screen.getByLabelText("Intervalo (minutos)").disabled).toBe(false);
   });
});

describe("Avisos del plan debajo del botón", () => {
   it("Merge: el error del plan aparece después de «Ejecutar merge»", async () => {
      bridge.pick_files.mockResolvedValue(["C:/Obra/audios/a.mp3", "C:/Obra/audios/b.mp3"]);
      bridge.get_file_info.mockImplementation(async (p) => ({ name: p, size_mb: 1, duration_seconds: 10 }));
      bridge.plan_merge.mockResolvedValue({ error: "Formato inválido." });
      render(MergeView, { props: { goHome: vi.fn() } });
      await flush();
      await fireEvent.click(screen.getByRole("button", { name: "Seleccionar manualmente" }));
      await flush();
      await settle();
      expect(isAfter(screen.getByRole("alert"), screen.getByRole("button", { name: "Ejecutar merge" }))).toBe(true);
   });
});

describe("Audio→Video", () => {
   it("«Detectando...» y su ausencia ocupan el mismo nodo reservado", async () => {
      const detect = pending();
      bridge.detect_encoders.mockReturnValue(detect.promise);
      render(AudioToVideoView, { props: { goHome: vi.fn() } });
      await flush();
      const line = screen.getByText("Detectando...").closest("span.min-h-4");
      expect(line).toBeTruthy();
      detect.resolve({ cpu: true, nvidia: true });
      await flush();
      expect(screen.queryByText("Detectando...")).toBeNull();
      expect(line.isConnected).toBe(true);
   });
});

describe("Nombres de archivo", () => {
   it("la caja del escaneo existe antes de elegir carpeta y tiene alto fijo en todos sus estados", async () => {
      const scan = pending();
      bridge.list_translation_models.mockResolvedValue(["m.gguf"]);
      bridge.list_prompt_languages.mockResolvedValue(["japanese"]);
      bridge.pick_folder.mockResolvedValue("C:/Obra");
      bridge.scan_filenames_folder.mockReturnValue(scan.promise);
      render(TranslateView, { props: { goHome: vi.fn() } });
      await flush();
      await fireEvent.click(screen.getByRole("button", { name: /Traducir en esta PC/ }));
      await fireEvent.click(screen.getByRole("button", { name: /^Nombres de archivo/ }));
      await flush();
      const box = () => screen.getByText(/Elige una carpeta para escanearla|Escaneando|elementos encontrados/).closest("div");
      expect(box().className).toContain("h-10");
      await fireEvent.click(screen.getByText("Sin seleccionar"));
      await flush();
      expect(box().textContent).toContain("Escaneando");
      expect(box().className).toContain("h-10");
      scan.resolve([{ path: "C:/Obra/a.mp3", relative_path: "a.mp3", needs_translation: true }]);
      await flush();
      expect(box().textContent).toContain("1 elementos encontrados");
      expect(box().className).toContain("h-10");
   });
});

describe("Pipeline", () => {
   it("la vista previa dibuja fuentes y pasos desde la plantilla antes de que llegue el resultado", async () => {
      const slow = pending();
      bridge.preview_pipeline.mockReturnValue(slow.promise);
      render(PipelineLaunch, {
         props: { template: forEditing(CATALOG.default_template), tools: TOOLS, goBack: vi.fn(), onEdit: vi.fn(), onStarted: vi.fn() },
      });
      await settle();
      expect(screen.getByText("Archivos de cada fuente")).toBeTruthy();
      expect(screen.getAllByText("Revisando…")).toHaveLength(CATALOG.default_template.sources.length);
      expect(screen.getByText("Qué hará cada paso")).toBeTruthy();
      expect(screen.getByText("Revisando la carpeta…")).toBeTruthy();
      const button = screen.getByRole("button", { name: "Ejecutar pipeline" });

      slow.resolve({
         sources: { voz: { files: ["C:/Obra/audios/01.mp3"], folder: "audios", error: null } },
         steps: {},
         issues: [{ level: "error", message: "«Transcribe»: algo" }],
      });
      await flush();
      expect(screen.getByText("01.mp3")).toBeTruthy();
      expect(isAfter(screen.getByText(/algo/), button)).toBe(true); // los problemas, debajo del botón
   });

   it("el inicio muestra «Cargando…» con el mismo alto mínimo que la lista", async () => {
      const slow = pending();
      bridge.list_pipeline_templates.mockReturnValue(slow.promise);
      bridge.list_pipeline_runs.mockResolvedValue([]);
      render(PipelineHome, { props: { goHome: vi.fn(), catalog: CATALOG, onEdit: vi.fn(), onLaunch: vi.fn(), onOpenRun: vi.fn() } });
      await flush();
      expect(screen.getAllByText("Cargando…")[0].className).toContain("min-h-16");
      slow.resolve([{ id: "asmr", name: "ASMR", updated_at: 1 }]);
      await flush();
      expect(screen.getByText("ASMR").closest("ul").className).toContain("min-h-16");
   });
});
