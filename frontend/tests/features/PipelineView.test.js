import { render, screen, cleanup, fireEvent, within } from "@testing-library/svelte";
import { tick } from "svelte";
import { vi, describe, it, expect, beforeEach, afterEach } from "vitest";

const bridge = vi.hoisted(() => {
   const fns = {};
   return new Proxy(fns, { get: (target, key) => (target[key] ??= vi.fn()) });
});
vi.mock("@shared/services/bridge.svelte.js", () => ({ bridge }));

import PipelineView from "@pipeline/PipelineView.svelte";
import PipelineEditor from "@pipeline/PipelineEditor.svelte";
import PipelineLaunch from "@pipeline/PipelineLaunch.svelte";
import PipelineRunView from "@pipeline/PipelineRunView.svelte";
import { pipelineState, pipelineProgress, currentJobId } from "@pipeline/pipelineState.svelte.js";
import { forEditing } from "@pipeline/pipelineTools.js";
import { appConfig } from "@shared/state/config.svelte.js";
import { progress } from "@shared/state/progress.svelte.js";
import { TRANSCRIBE_CAPS } from "./transcribeCaps.js";
import { CATALOG, TOOLS, VIDEO_CAPS, runSnapshot } from "./pipelineFixtures.js";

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
const emit = (name, detail) => window.dispatchEvent(new CustomEvent(name, { detail }));

beforeEach(() => {
   vi.useFakeTimers();
   localStorage.clear();
   vi.resetAllMocks();
   progress.reset();
   pipelineState.reset();
   appConfig.baseFolder = "C:/Obra";
   appConfig.transcription = TRANSCRIBE_CAPS;
   appConfig.videoEncoding = VIDEO_CAPS;
   bridge.get_pipeline_catalog.mockResolvedValue(CATALOG);
   bridge.list_pipeline_templates.mockResolvedValue([]);
   bridge.list_pipeline_runs.mockResolvedValue([]);
   bridge.get_active_pipeline_run.mockResolvedValue(null);
   bridge.validate_pipeline.mockResolvedValue({ issues: [] });
});
afterEach(() => {
   cleanup();
   vi.useRealTimers();
});

// ── Estado global ─────────────────────────────────────────────────────────────

describe("pipelineState", () => {
   it("toma el estado de cada audiotools:pipeline:run y apunta progress al job del paso en curso", () => {
      const run = runSnapshot({ current_step: "transcribir" });
      run.steps[0] = { ...run.steps[0], state: "running", job_id: "pl-1-transcribir-1" };
      emit("audiotools:pipeline:run", { run_id: "run-1", run });
      expect(pipelineState.running).toBe(true);
      expect(progress.jobId).toBe("pl-1-transcribir-1");
      expect(progress.running).toBe(true);
      expect(currentJobId(run)).toBe("pl-1-transcribir-1");

      emit("audiotools:pipeline:run", { run_id: "run-1", run: { ...run, state: "ok", current_step: null } });
      expect(pipelineState.running).toBe(false);
   });

   it("un paso de Translate crea el estado de su progreso al arrancar el job; otro paso lo descarta", () => {
      const run = runSnapshot({ current_step: "traducir" });
      run.steps[1] = { ...run.steps[1], state: "running", job_id: "pl-1-traducir-1" };
      emit("audiotools:pipeline:run", { run_id: "run-1", run });
      const srt = pipelineProgress.srt;
      expect(srt).not.toBeNull();
      emit("audiotools:translation:work_info_stream", { text: "Una obra" });
      expect(srt.workInfoText).toBe("Una obra");

      // El mismo job vuelve a llegar (cada cambio del run se emite entero): no se pierde lo recibido.
      emit("audiotools:pipeline:run", { run_id: "run-1", run: { ...run, steps: [...run.steps] } });
      expect(pipelineProgress.srt).toBe(srt);

      const next = structuredClone(run);
      next.current_step = "video";
      next.steps[1].state = "ok";
      next.steps[2] = { ...next.steps[2], state: "running", job_id: "pl-1-video-1" };
      emit("audiotools:pipeline:run", { run_id: "run-1", run: next });
      expect(pipelineProgress.srt).toBeNull();
      // El anterior dejó de escuchar.
      emit("audiotools:translation:work_info_stream", { text: "Otra" });
      expect(srt.workInfoText).toBe("Una obra");
   });

   it("acumula los avisos de la ejecución actual y descarta los de otra", () => {
      emit("audiotools:pipeline:run", { run_id: "run-1", run: runSnapshot() });
      emit("audiotools:pipeline:alert", { run_id: "run-1", step_id: "traducir", step_label: "Translate", state: "failed", message: "x" });
      emit("audiotools:pipeline:alert", { run_id: "otra", step_id: "a", step_label: "a", state: "failed", message: "y" });
      expect(pipelineState.alerts.map((a) => a.message)).toEqual(["x"]);
      pipelineState.dismiss(0);
      expect(pipelineState.alerts).toEqual([]);
   });
});

// ── Vista principal ───────────────────────────────────────────────────────────

describe("PipelineView", () => {
   it("sin plantillas ofrece empezar desde la de ASMR y abre el editor con ella", async () => {
      render(PipelineView, { props: { goHome: vi.fn() } });
      await flush();
      expect(screen.getByText(/Todavía no hay plantillas/)).toBeTruthy();
      await fireEvent.click(screen.getByRole("button", { name: "+ Desde la plantilla ASMR" }));
      await flush();
      expect(screen.getByLabelText("Nombre del pipeline").value).toBe(CATALOG.default_template.name);
      await openTab("Pasos");
      expect(screen.getAllByRole("article")).toHaveLength(4);
   });

   it("si hay una ejecución en curso (la UI se recargó) va directo a verla", async () => {
      bridge.get_active_pipeline_run.mockResolvedValue(runSnapshot());
      render(PipelineView, { props: { goHome: vi.fn() } });
      await flush();
      expect(screen.getByRole("button", { name: "Cancelar pipeline" })).toBeTruthy();
   });

   it("un fallo al cargar el catálogo se muestra", async () => {
      bridge.get_pipeline_catalog.mockRejectedValue(new Error("sin backend"));
      render(PipelineView, { props: { goHome: vi.fn() } });
      await flush();
      expect(screen.getByRole("alert").textContent).toContain("sin backend");
   });
});

// ── Editor ────────────────────────────────────────────────────────────────────

async function openTab(name) {
   await fireEvent.click(screen.getByRole("tab", { name: new RegExp(`^${name}`) }));
   await flush();
}

function mountEditor(template = forEditing(CATALOG.default_template)) {
   const onLaunch = vi.fn();
   render(PipelineEditor, { props: { template, tools: TOOLS, goBack: vi.fn(), onLaunch } });
   return { onLaunch };
}

const lastValidated = () => bridge.validate_pipeline.mock.calls.at(-1)?.[0];

describe("PipelineEditor", () => {
   it("valida en vivo la plantilla con los parámetros recalculados desde los ajustes", async () => {
      mountEditor();
      await settle();
      const sent = lastValidated();
      expect(sent.steps.map((s) => s.tool)).toEqual(["transcribe", "translate", "audio_to_video", "embed_subtitles"]);
      expect(sent.steps[2].params).toMatchObject({ background_mode: "slideshow", fps: 30, resolution: "1920x1080", slide_seconds: 20 });
      expect(sent.steps[0].params.model_size).toBe("large-v3");
   });

   it("marca en rojo el paso con errores y lista el problema", async () => {
      bridge.validate_pipeline.mockResolvedValue({
         issues: [{ level: "error", step: "traducir", message: "«Translate (.srt)»: Elige un modelo de traducción." }],
      });
      mountEditor();
      await settle();
      await openTab("Pasos");
      const step = screen.getByRole("article", { name: /Paso 2/ });
      expect(step.className).toContain("border-red-500/40");
      const summary = within(screen.getByTestId("pipeline-editor-actions")).getByRole("button", { name: /1 error/ });
      expect(summary.getAttribute("aria-expanded")).toBe("false");
      expect(screen.queryByText(/Elige un modelo de traducción/)).toBeNull();
      await fireEvent.click(summary);
      await flush();
      expect(summary.getAttribute("aria-expanded")).toBe("true");
      expect(screen.getByText(/Elige un modelo de traducción/).textContent).toContain("Paso 2 ·");
      expect(screen.getByRole("button", { name: "Guardar y ejecutar" }).disabled).toBe(true);
   });

   it("cambiar una conexión se refleja en lo que se valida", async () => {
      mountEditor();
      await settle();
      await openTab("Pasos");
      await fireEvent.change(screen.getByLabelText("Subtítulos", { selector: "#in-subtitulos-subtitle" }), {
         target: { value: "step:transcribir" },
      });
      await settle();
      expect(lastValidated().steps[3].inputs.subtitle).toBe("step:transcribir");
   });

   it("agregar un paso sugiere la salida más reciente del tipo de su entrada", async () => {
      mountEditor();
      await openTab("Pasos");
      await fireEvent.click(within(screen.getByRole("group", { name: "Agregar paso" })).getByRole("button", { name: /Incrustar subtítulos/ }));
      await settle();
      const added = lastValidated().steps.at(-1);
      expect(added.tool).toBe("embed_subtitles");
      expect(added.inputs).toEqual({ video: "step:subtitulos", subtitle: "step:traducir" });
   });

   it("subir un paso por encima de su dependencia la desconecta", async () => {
      mountEditor();
      await openTab("Pasos");
      await fireEvent.click(screen.getByRole("button", { name: "Subir el paso 2" }));
      await settle();
      expect(lastValidated().steps[0].id).toBe("traducir");
      expect(lastValidated().steps[0].inputs).toEqual({});
   });

   it("quitar una fuente la desconecta de los pasos", async () => {
      mountEditor();
      await fireEvent.click(screen.getByRole("button", { name: /Quitar la fuente Imágenes/ }));
      await settle();
      expect(lastValidated().sources.map((s) => s.id)).toEqual(["voz", "final"]);
      expect(lastValidated().steps[2].inputs).toEqual({ audio: "source:final" });
   });

   it("las opciones de un paso usan el formulario de la tool y cambian sus parámetros", async () => {
      mountEditor();
      await openTab("Pasos");
      await fireEvent.click(within(screen.getByRole("group", { name: "Agregar paso" })).getByRole("button", { name: /Optimizar imagen/ }));
      await flush();
      const step = screen.getByRole("article", { name: /Paso 5/ }); // Optimizar imagen
      await fireEvent.click(within(step).getByRole("button", { name: "Opciones…" }));
      await flush();
      const dialog = screen.getByRole("dialog", { name: /Opciones: Optimizar imagen/ });
      await fireEvent.input(within(dialog).getByLabelText("Peso máximo (kb)"), { target: { value: "350" } });
      await settle();
      expect(lastValidated().steps[4].params).toEqual({ max_kb: 350 });
   });

   it("Audio→Video: el slideshow se configura en el paso con el mismo formulario que la tool", async () => {
      bridge.detect_encoders.mockResolvedValue({ cpu: true, nvidia: true });
      mountEditor();
      await openTab("Pasos");
      await fireEvent.click(within(screen.getByRole("article", { name: /Paso 3/ })).getByRole("button", { name: "Opciones…" }));
      await flush();
      const dialog = screen.getByRole("dialog", { name: /Opciones: Audio → Video/ });
      await fireEvent.click(within(dialog).getByRole("switch", { name: "Movimiento sutil" }));
      await fireEvent.input(within(dialog).getByLabelText("Segundos por imagen"), { target: { value: "45" } });
      await settle();
      expect(lastValidated().steps[2].params).toMatchObject({ background_mode: "slideshow", motion: false, slide_seconds: 45 });

      await fireEvent.click(within(within(dialog).getByRole("group", { name: "Fondo" })).getByRole("button", { name: "Imagen fija" }));
      await settle();
      expect(lastValidated().steps[2].params).not.toHaveProperty("background_mode");
      expect(lastValidated().steps[2].params.fps).toBe(1);
   });

   it("Translate: el modelo se elige con TranslationSettings y queda en la plantilla, no en localStorage", async () => {
      bridge.list_translation_models.mockResolvedValue(["a.gguf", "b.gguf"]);
      bridge.list_prompt_languages.mockResolvedValue(["japanese", "chinese"]);
      mountEditor();
      await openTab("Pasos");
      await fireEvent.click(within(screen.getByRole("article", { name: /Paso 2/ })).getByRole("button", { name: "Opciones…" }));
      await flush();
      const dialog = screen.getByRole("dialog", { name: /Opciones: Translate/ });
      await fireEvent.change(within(dialog).getByLabelText("Modelo"), { target: { value: "b.gguf" } });
      await settle();
      expect(lastValidated().steps[1].params.model).toBe("b.gguf");
      expect(localStorage.getItem("translate_srt_local_config")).toBeNull();
   });

   it("guardar avisa si quedan errores y Guardar y ejecutar solo sigue si no hay", async () => {
      bridge.save_pipeline_template.mockResolvedValue({ ok: true, issues: [] });
      const { onLaunch } = mountEditor();
      await settle();
      await fireEvent.click(screen.getByRole("button", { name: "Guardar y ejecutar" }));
      await flush();
      expect(bridge.save_pipeline_template).toHaveBeenCalledTimes(1);
      expect(onLaunch).toHaveBeenCalledTimes(1);

      bridge.save_pipeline_template.mockResolvedValue({ ok: true, issues: [{ level: "error", message: "x" }] });
      await fireEvent.click(screen.getByRole("button", { name: "Guardar" }));
      await flush();
      expect(screen.getByText("Guardado, con 1 error(es) por resolver.")).toBeTruthy();

      bridge.save_pipeline_template.mockResolvedValue({ error: "forma inválida" });
      await fireEvent.click(screen.getByRole("button", { name: "Guardar" }));
      await flush();
      expect(screen.getByRole("alert").textContent).toBe("forma inválida");
   });

   // ── Pestañas, mapa y fuentes de subtítulos ──

   it("Fuentes y Pasos van en pestañas, con cuántos hay y un aviso si tienen errores", async () => {
      bridge.validate_pipeline.mockResolvedValue({ issues: [{ level: "error", step: "traducir", message: "x" }] });
      mountEditor();
      await settle();
      const [sources, steps] = screen.getAllByRole("tab");
      expect(sources.getAttribute("aria-selected")).toBe("true");
      expect(sources.textContent).toContain("(3)");
      expect(sources.textContent).not.toContain("con errores");
      expect(steps.textContent).toContain("(4)");
      expect(steps.textContent).toContain("con errores");
      expect(screen.queryByRole("article")).toBeNull();
      await fireEvent.keyDown(sources, { key: "ArrowRight" });
      await flush();
      expect(steps.getAttribute("aria-selected")).toBe("true");
      expect(screen.getAllByRole("article")).toHaveLength(4);
   });

   it("Guardar y Guardar y ejecutar van fijos arriba, antes del nombre, con el mapa fijo justo debajo", async () => {
      mountEditor();
      await settle();
      const actions = screen.getByTestId("pipeline-editor-actions");
      expect(actions.className).toMatch(/\bsticky\b.*\btop-0\b.*\bh-14\b/);
      expect(screen.getByTestId("pipeline-editor-sticky").className).toMatch(/\bsticky\b.*\btop-14\b/);
      expect(within(actions).getByRole("button", { name: "Guardar" })).toBeTruthy();
      expect(within(actions).getByRole("button", { name: "Guardar y ejecutar" })).toBeTruthy();
      const name = screen.getByLabelText("Nombre del pipeline");
      expect(actions.compareDocumentPosition(name) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
   });

   it("junto a Guardar se ve el estado de la configuración: sin problemas, avisos o errores", async () => {
      mountEditor();
      await settle();
      const actions = () => screen.getByTestId("pipeline-editor-actions");
      expect(actions().textContent).toContain("Sin problemas de configuración");
      expect(within(actions()).queryByRole("button", { name: /aviso|error/ })).toBeNull();
      cleanup();

      bridge.validate_pipeline.mockResolvedValue({ issues: [
         { level: "warning", source: "voz", message: "a" }, { level: "warning", source: "final", message: "b" },
      ] });
      mountEditor();
      await settle();
      expect(within(actions()).getByRole("button", { name: /2 avisos/ }).className).toContain("text-yellow-400");
      cleanup();

      bridge.validate_pipeline.mockRejectedValue(new Error("Fuente 1 («S»): mal"));
      mountEditor();
      await settle();
      expect(within(actions()).getByRole("button", { name: /Fuente 1 \(«S»\): mal/ }).className).toContain("text-red-400");
   });

   it("los botones para agregar fuentes y pasos llevan su ícono", async () => {
      mountEditor();
      await settle();
      // El ícono es decorativo (aria-hidden): el nombre accesible sigue siendo "+ audio".
      expect(screen.getByRole("button", { name: "+ audio" }).textContent).toContain("🎵");
      expect(screen.getByRole("button", { name: "+ subtítulos" }).textContent).toContain("💬");
      await openTab("Pasos");
      const add = screen.getByRole("group", { name: "Agregar paso" });
      expect(within(add).getByRole("button", { name: /Transcribe/ }).textContent).toContain("📝");
      expect(screen.queryByLabelText("Agregar paso", { selector: "select" })).toBeNull();
   });

   it("cambiar de pestaña no cambia el alto: los dos paneles siguen montados y el inactivo queda oculto e inerte", async () => {
      mountEditor();
      await settle();
      const panel = (id) => document.getElementById(`pipeline-panel-${id}`);
      expect(panel("steps")).toBeTruthy();
      expect(panel("steps").style.visibility).toBe("hidden");
      expect(panel("steps").inert).toBe(true);
      expect(panel("sources").inert).toBeFalsy();
      await openTab("Pasos");
      expect(panel("sources").style.visibility).toBe("hidden");
      expect(panel("steps").style.visibility).toBe("");
      expect(panel("sources").style.gridArea).toBe(panel("steps").style.gridArea);
   });

   it("el mapa de conexiones está siempre a la vista y un clic en un nodo va a esa fuente o paso", async () => {
      mountEditor();
      await settle();
      const sticky = screen.getByTestId("pipeline-editor-sticky");
      expect(sticky.className).toContain("sticky");
      await fireEvent.click(within(sticky).getByRole("button", { name: /Ir a el paso 3\./ }));
      await flush();
      expect(screen.getByRole("tab", { name: /^Pasos/ }).getAttribute("aria-selected")).toBe("true");
      expect(document.activeElement).toBe(screen.getByRole("article", { name: /Paso 3/ }));
      await fireEvent.keyDown(within(sticky).getByRole("button", { name: /Ir a la fuente Imágenes/ }), { key: "Enter" });
      await flush();
      expect(screen.getByRole("tab", { name: /^Fuentes/ }).getAttribute("aria-selected")).toBe("true");
      expect(document.activeElement.id).toBe("source-card-imagenes");
   });

   it("una fuente de subtítulos nueva usa transcriptions/english, elegido de un desplegable", async () => {
      mountEditor({ ...forEditing(CATALOG.default_template), sources: [] });
      await fireEvent.click(screen.getByRole("button", { name: "+ subtítulos" }));
      await settle();
      expect(lastValidated().sources[0]).toMatchObject({ kind: "subtitle", rule: "folder", folder: "transcriptions/english" });
      const select = screen.getByLabelText("Archivos");
      expect(select.value).toBe("transcriptions/english");
      expect(screen.queryByLabelText("Carpeta (relativa a la carpeta base)")).toBeNull();

      await fireEvent.change(select, { target: { value: "transcriptions/japanese" } });
      await settle();
      expect(lastValidated().sources[0].folder).toBe("transcriptions/japanese");
   });

   it("Otra carpeta… deja escribirla o elegirla con el diálogo, relativa a la carpeta base", async () => {
      mountEditor({ ...forEditing(CATALOG.default_template), sources: [] });
      await fireEvent.click(screen.getByRole("button", { name: "+ subtítulos" }));
      await flush();
      await fireEvent.change(screen.getByLabelText("Archivos"), { target: { value: "__custom" } });
      await flush();
      const input = screen.getByLabelText("Carpeta (relativa a la carpeta base)");
      await fireEvent.input(input, { target: { value: "transcriptions/spanish" } });
      await settle();
      expect(lastValidated().sources[0].folder).toBe("transcriptions/spanish");

      bridge.pick_folder.mockResolvedValue("C:\\Obra\\subs\\es");
      await fireEvent.click(screen.getByRole("button", { name: /^Elegir la carpeta/ }));
      await settle();
      expect(bridge.pick_folder).toHaveBeenCalledWith("C:/Obra");
      expect(lastValidated().sources[0].folder).toBe("subs/es");

      bridge.pick_folder.mockResolvedValue("D:/otra");
      await fireEvent.click(screen.getByRole("button", { name: /^Elegir la carpeta/ }));
      await flush();
      expect(screen.getByRole("alert").textContent).toContain("dentro de la carpeta base");
      expect(lastValidated().sources[0].folder).toBe("subs/es");
   });

   it("un error al guardar igual al de la validación no se muestra dos veces", async () => {
      bridge.validate_pipeline.mockRejectedValue(new Error("Fuente 1 («S»): La carpeta de la fuente no puede estar vacía."));
      bridge.save_pipeline_template.mockResolvedValue({ error: "Fuente 1 («S»): La carpeta de la fuente no puede estar vacía." });
      mountEditor();
      await settle();
      await fireEvent.click(screen.getByRole("button", { name: "Guardar" }));
      await flush();
      expect(screen.getAllByText(/La carpeta de la fuente no puede estar vacía/)).toHaveLength(1);
      expect(screen.getByRole("tab", { name: /^Fuentes/ }).textContent).toContain("con errores");
   });
});

// ── Ejecutar ──────────────────────────────────────────────────────────────────

const VOZ = ["C:/Obra/audios/noSe/01.mp3", "C:/Obra/audios/noSe/02.mp3"];

function previewResult(overrides = {}) {
   const files = overrides.voz ?? VOZ;
   return {
      sources: {
         voz: { id: "voz", folder: "audios/noSe", files, error: null },
         final: { id: "final", folder: "audios/se", files: ["C:/Obra/audios/se/01.mp3"], error: null },
         imagenes: { id: "imagenes", folder: "images", files: ["C:/Obra/images/portada.png", "C:/Obra/images/extra.jpg"], error: null },
      },
      steps: {
         transcribir: { inputs: { audio: files.length }, outputs: files.length, unmatched: [], will_skip: 1, empty: false },
         traducir: { inputs: { subtitle: 2 }, outputs: 2, unmatched: [], will_skip: null, empty: false },
         video: { inputs: { audio: 1, image: 2 }, outputs: 1, unmatched: [], will_skip: null, empty: false },
         subtitulos: { inputs: { video: 1, subtitle: 2 }, outputs: 1, unmatched: ["02"], will_skip: null, empty: false },
      },
      issues: [{ level: "warning", step: "subtitulos", message: "«Incrustar subtítulos»: 1 archivo(s) sin pareja quedarán fuera: 02" }],
   };
}

function mountLaunch() {
   const onStarted = vi.fn();
   render(PipelineLaunch, {
      props: { template: forEditing(CATALOG.default_template), tools: TOOLS, goBack: vi.fn(), onEdit: vi.fn(), onStarted },
   });
   return { onStarted };
}

describe("PipelineLaunch", () => {
   beforeEach(() => {
      bridge.preview_pipeline.mockImplementation(async (t, base, overrides) => previewResult(overrides));
   });

   it("muestra qué toma cada fuente y qué hará cada paso", async () => {
      mountLaunch();
      await settle();
      expect(bridge.preview_pipeline).toHaveBeenCalledWith(expect.objectContaining({ id: "asmr" }), "C:/Obra", {}, {});
      expect(screen.getAllByText("01.mp3", { selector: "span" })).toHaveLength(2); // voz y final
      expect(screen.getByText(/1 ya hecho\(s\), se omitirán/)).toBeTruthy();
      expect(screen.getByText("portada.png")).toBeTruthy(); // todas las imágenes del slideshow
      expect(screen.getByText(/· 1 sin pareja/)).toBeTruthy();
      expect(screen.getByText(/sin pareja quedarán fuera: 02/)).toBeTruthy();
   });

   it("desmarcar un archivo lo manda como selección manual de esa fuente", async () => {
      mountLaunch();
      await settle();
      const box = screen.getAllByRole("checkbox")[1]; // 02.mp3 de la fuente voz
      await fireEvent.click(box);
      await settle();
      expect(bridge.preview_pipeline.mock.calls.at(-1)[2]).toEqual({ voz: [VOZ[0]] });
      // Sigue en la lista (desmarcado) para poder volver a marcarlo.
      expect(screen.getAllByRole("checkbox")[1].checked).toBe(false);
      await fireEvent.click(screen.getAllByRole("checkbox")[1]);
      await settle();
      expect(bridge.preview_pipeline.mock.calls.at(-1)[2]).toEqual({});
   });

   it("ejecuta con la plantilla, la carpeta, el título y la selección", async () => {
      bridge.run_pipeline.mockResolvedValue({ run_id: "run-9" });
      const { onStarted } = mountLaunch();
      await settle();
      await fireEvent.input(screen.getByLabelText("Título de la obra"), { target: { value: "Obra 1" } });
      await fireEvent.click(screen.getByRole("button", { name: "Ejecutar pipeline" }));
      await flush();
      const sent = bridge.run_pipeline.mock.calls[0][0];
      expect(sent).toMatchObject({ base_folder: "C:/Obra", run_params: { raw_title: "Obra 1", raw_publisher_info: "" }, overrides: {} });
      expect(sent.template.steps).toHaveLength(4);
      expect(onStarted).toHaveBeenCalledWith("run-9");
   });

   it("con errores en la vista previa no se puede ejecutar; un rechazo del backend se muestra", async () => {
      bridge.preview_pipeline.mockResolvedValue({ ...previewResult(), issues: [{ level: "error", message: "«Transcribe»: «Audios» no recibe ningún archivo." }] });
      mountLaunch();
      await settle();
      expect(screen.getByRole("button", { name: "Ejecutar pipeline" }).disabled).toBe(true);
      cleanup();

      bridge.preview_pipeline.mockResolvedValue(previewResult());
      bridge.run_pipeline.mockResolvedValue({ error: "Ya hay un pipeline en ejecución." });
      mountLaunch();
      await settle();
      await fireEvent.click(screen.getByRole("button", { name: "Ejecutar pipeline" }));
      await flush();
      expect(screen.getByRole("alert").textContent).toBe("Ya hay un pipeline en ejecución.");
   });

   it("no ejecuta mientras otra tool o un pipeline están corriendo", async () => {
      mountLaunch();
      await settle();
      progress.running = true;
      await flush();
      expect(screen.getByRole("button", { name: "Ejecutar pipeline" }).disabled).toBe(true);
   });

   it("Cambiar carpeta… usa otra carpeta para esa fuente (descarta su selección) y se ejecuta con ella", async () => {
      bridge.pick_folder.mockResolvedValue("C:\\Obra\\MP3\\SEなし");
      bridge.run_pipeline.mockResolvedValue({ run_id: "run-9" });
      mountLaunch();
      await settle();
      await fireEvent.click(screen.getAllByRole("checkbox")[1]); // una selección manual de la fuente voz
      await settle();
      expect(bridge.preview_pipeline.mock.calls.at(-1)[2]).toEqual({ voz: [VOZ[0]] });

      await fireEvent.click(screen.getByRole("button", { name: "Cambiar la carpeta de Audios voz (sin SFX)" }));
      await settle();
      expect(bridge.pick_folder).toHaveBeenCalledWith("C:/Obra");
      const [, , overrides, folders] = bridge.preview_pipeline.mock.calls.at(-1);
      expect(folders).toEqual({ voz: "MP3/SEなし" });
      expect(overrides).toEqual({});
      expect(screen.getByText(/elegida a mano/)).toBeTruthy();

      await fireEvent.click(screen.getByRole("button", { name: "Ejecutar pipeline" }));
      await flush();
      expect(bridge.run_pipeline.mock.calls[0][0].folders).toEqual({ voz: "MP3/SEなし" });

      await fireEvent.click(screen.getByRole("button", { name: "Volver a la carpeta de la regla: Audios voz (sin SFX)" }));
      await settle();
      expect(bridge.preview_pipeline.mock.calls.at(-1)[3]).toEqual({});
   });

   it("mientras se lee una carpeta, la fuente muestra un spinner (y nunca los archivos de la carpeta anterior)", async () => {
      let resolve;
      bridge.preview_pipeline.mockImplementation(() => new Promise((r) => (resolve = r)));
      mountLaunch();
      await settle();
      expect(screen.getAllByRole("status").length).toBe(3); // las tres fuentes, al cargar
      resolve(previewResult());
      await settle();
      expect(screen.queryAllByRole("status")).toHaveLength(0);
      expect(screen.getAllByText("01.mp3", { selector: "span" })).toHaveLength(2);

      bridge.pick_folder.mockResolvedValue("C:\\Obra\\MP3\\SEなし");
      await fireEvent.click(screen.getByRole("button", { name: "Cambiar la carpeta de Audios voz (sin SFX)" }));
      await settle();
      expect(screen.getAllByRole("status")).toHaveLength(1);
      expect(screen.getAllByText("01.mp3", { selector: "span" })).toHaveLength(1); // solo la fuente final
      expect(screen.queryByText("02.mp3")).toBeNull();

      const next = previewResult();
      next.sources.voz = { id: "voz", folder: "MP3/SEなし", files: ["C:/Obra/MP3/SEなし/A.mp3"], error: null };
      resolve(next);
      await settle();
      expect(screen.queryAllByRole("status")).toHaveLength(0);
      expect(screen.getByText("A.mp3")).toBeTruthy();
   });

   it("una carpeta fuera de la carpeta base no se acepta", async () => {
      bridge.pick_folder.mockResolvedValue("D:\\Otra");
      mountLaunch();
      await settle();
      await fireEvent.click(screen.getByRole("button", { name: "Cambiar la carpeta de Audios voz (sin SFX)" }));
      await settle();
      expect(screen.getByRole("alert").textContent).toContain("dentro de la carpeta base");
      expect(bridge.preview_pipeline.mock.calls.at(-1)[3]).toEqual({});
   });
});

// ── Ejecución ─────────────────────────────────────────────────────────────────

describe("PipelineRunView", () => {
   function liveRun(stepPatch = {}) {
      const run = runSnapshot({ current_step: "transcribir" });
      run.steps[0] = {
         ...run.steps[0], state: "running", job_id: "pl-1-transcribir-1",
         items: [
            { key: "01", input: "a/01.mp3", output: "t/01.srt", state: "existed" },
            { key: "02", input: "a/02.mp3", output: "t/02.srt", state: "pending" },
         ],
         ...stepPatch,
      };
      return run;
   }

   it("muestra el estado de cada paso, la matriz y el avance del paso en curso", async () => {
      emit("audiotools:pipeline:run", { run_id: "run-1", run: liveRun() });
      render(PipelineRunView, { props: { tools: TOOLS, run: null, goBack: vi.fn() } });
      await flush();
      const steps = within(screen.getByRole("list", { name: "Pasos" })).getAllByRole("listitem");
      expect(steps[0].textContent).toContain("En curso · 1/2");
      expect(steps[1].textContent).toContain("Pendiente");
      expect(screen.getByRole("button", { name: "Ver logs" })).toBeTruthy();
      const rows = screen.getAllByRole("row");
      expect(rows[1].textContent).toContain("01");
      expect(within(rows[1]).getAllByRole("cell")[0].textContent.trim()).toBe("=");
   });

   it("cancelar pide cancelar el pipeline", async () => {
      emit("audiotools:pipeline:run", { run_id: "run-1", run: liveRun() });
      render(PipelineRunView, { props: { tools: TOOLS, run: null, goBack: vi.fn() } });
      await flush();
      await fireEvent.click(screen.getByRole("button", { name: "Cancelar pipeline" }));
      await flush();
      expect(bridge.cancel_pipeline).toHaveBeenCalledTimes(1);
      expect(screen.getByRole("button", { name: "Cancelando..." }).disabled).toBe(true);
   });

   it("un fallo aparece como aviso; al terminar se puede reintentar", async () => {
      emit("audiotools:pipeline:run", { run_id: "run-1", run: liveRun() });
      emit("audiotools:pipeline:alert", { run_id: "run-1", step_id: "transcribir", step_label: "Transcribe", state: "failed", message: "CUDA out of memory" });
      render(PipelineRunView, { props: { tools: TOOLS, run: null, goBack: vi.fn() } });
      await flush();
      const alert = screen.getByRole("alert");
      expect(alert.textContent).toContain("Transcribe: Falló");
      expect(alert.textContent).toContain("CUDA out of memory");
      expect(screen.queryByRole("button", { name: /Reintentar/ })).toBeNull(); // todavía corre

      const finished = liveRun({ state: "failed", message: "CUDA out of memory" });
      emit("audiotools:pipeline:run", { run_id: "run-1", run: { ...finished, state: "failed", current_step: null } });
      await flush();
      bridge.resume_pipeline.mockResolvedValue({ run_id: "run-1" });
      await fireEvent.click(screen.getByRole("button", { name: /Reintentar desde el primer paso sin terminar/ }));
      await flush();
      expect(bridge.resume_pipeline).toHaveBeenCalledWith("run-1");
      expect(screen.queryByRole("alert")).toBeNull();
   });

   it("una ejecución guardada se puede mirar y reintentar aunque no esté en vivo", async () => {
      const saved = runSnapshot({ run_id: "run-old", state: "partial" });
      saved.steps[0].state = "partial";
      bridge.resume_pipeline.mockResolvedValue({ error: "No se encontró esa ejecución." });
      render(PipelineRunView, { props: { tools: TOOLS, run: saved, goBack: vi.fn() } });
      await flush();
      expect(screen.getByText(/Terminado a medias/)).toBeTruthy();
      await fireEvent.click(screen.getByRole("button", { name: /Reintentar/ }));
      await flush();
      expect(screen.getByRole("alert").textContent).toBe("No se encontró esa ejecución.");
   });
   // ── Progreso detallado y tiempos ──

   const openDetail = async () => {
      await fireEvent.click(screen.getByRole("button", { name: "Ver progreso detallado" }));
      await flush();
      return screen.getByRole("dialog");
   };

   function translateRun(job_id = "pl-1-traducir-1") {
      const run = runSnapshot({ current_step: "traducir" });
      run.steps[0] = { ...run.steps[0], state: "ok", job_id: "pl-1-transcribir-1", started_at: 900, finished_at: 960 };
      run.steps[1] = {
         ...run.steps[1], state: "running", job_id, started_at: 990,
         items: [
            { key: "01", input: "t/01.srt", output: "e/01.srt", state: "existed" },
            { key: "02", input: "t/02.srt", output: "e/02.srt", state: "pending" },
            { key: "03", input: "t/03.srt", output: "e/03.srt", state: "pending" },
         ],
      };
      return run;
   }

   it("Translate: el progreso detallado se abre en un modal con lo que llegó antes de abrirlo", async () => {
      emit("audiotools:pipeline:run", { run_id: "run-1", run: translateRun() });
      emit("audiotools:translation:step", { step: "work_info", status: "active" });
      emit("audiotools:translation:work_info_stream", { text: "Texto del work info" });
      render(PipelineRunView, { props: { tools: TOOLS, run: null, goBack: vi.fn() } });
      await flush();

      const dialog = await openDetail();
      expect(within(dialog).getByRole("heading").textContent).toContain("2.");
      expect(within(dialog).getByRole("textbox").value).toBe("Texto del work info");
      expect(within(dialog).getByRole("button", { name: "Prompt" })).toBeTruthy();

      // La lista de archivos es la del job: sin el que "ya estaba".
      emit("audiotools:translation:lines", { file_index: 1, lines_done_file: 5, lines_total_file: 10, lines_done_global: 15, lines_total_global: 20 });
      await fireEvent.click(within(dialog).getByRole("button", { name: /Traducción/ }));
      await flush();
      expect(dialog.textContent).toContain("02.srt");
      expect(dialog.textContent).toContain("03.srt");
      expect(dialog.textContent).not.toContain("01.srt");
      expect(dialog.textContent).toContain("15/20 líneas");
   });

   it("el modal se cierra solo cuando empieza otro job, y no se reabre al reintentar el paso", async () => {
      emit("audiotools:pipeline:run", { run_id: "run-1", run: liveRun() });
      render(PipelineRunView, { props: { tools: TOOLS, run: null, goBack: vi.fn() } });
      await flush();
      const dialog = await openDetail();
      expect(within(dialog).queryByRole("button", { name: "Prompt" })).toBeNull();
      emit("audiotools:progress", { job_id: "pl-1-transcribir-1", value: 0.5, file_index: 0, file_progress: 0.5, completed: 0, total: 1 });
      await flush();
      expect(dialog.textContent).toContain("50%");
      expect(dialog.textContent).toContain("02.mp3");
      expect(dialog.textContent).not.toContain("01.mp3");

      // El mismo paso con otro job (reintento): el modal no sigue mostrando el job viejo ni se reabre.
      emit("audiotools:pipeline:run", { run_id: "run-1", run: liveRun({ job_id: "pl-1-transcribir-2", attempt: 2 }) });
      await flush();
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.getByRole("button", { name: "Ver progreso detallado" })).toBeTruthy();
   });

   it("una ejecución guardada (que no es la del store) no ofrece progreso detallado", async () => {
      const saved = runSnapshot({ run_id: "run-old", state: "ok" });
      saved.steps[0] = { ...saved.steps[0], state: "ok", job_id: "pl-old-transcribir-1" };
      progress.jobId = "pl-old-transcribir-1";
      render(PipelineRunView, { props: { tools: TOOLS, run: saved, goBack: vi.fn() } });
      await flush();
      expect(screen.queryByRole("button", { name: "Ver progreso detallado" })).toBeNull();
   });

   it("cada paso muestra su tiempo (en vivo mientras corre) y el encabezado la suma", async () => {
      vi.setSystemTime(1_000_000); // 1000 s
      emit("audiotools:pipeline:run", { run_id: "run-1", run: translateRun() });
      render(PipelineRunView, { props: { tools: TOOLS, run: null, goBack: vi.fn() } });
      await flush();
      const steps = () => within(screen.getByRole("list", { name: "Pasos" })).getAllByRole("listitem");
      expect(steps()[0].textContent).toContain("1m 00s");
      expect(steps()[1].textContent).toContain("10s");
      expect(steps()[2].textContent).not.toMatch(/\d+s/);
      expect(screen.getByTitle("Tiempo total de los pasos").textContent).toContain("1m 10s");

      await vi.advanceTimersByTimeAsync(5000);
      await flush();
      expect(steps()[1].textContent).toContain("15s");
      expect(screen.getByTitle("Tiempo total de los pasos").textContent).toContain("1m 15s");
   });
   // ── Resultados ──

   function finishedRun(state = "ok") {
      const run = runSnapshot({ state, current_step: null, finished_at: 2000 });
      const out = (dir, key, ext) => ({ path: `C:/Obra/${dir}/${key}.${ext}`, kind: "x", key, attrs: {} });
      run.steps[0] = { ...run.steps[0], state: "ok", outputs: [out("transcriptions/japanese", "01", "srt")],
         items: [{ key: "01", input: "a/01.mp3", output: "C:/Obra/transcriptions/japanese/01.srt", state: "ok" }] };
      run.steps[1] = { ...run.steps[1], state: "skipped", outputs: [out("transcriptions/english", "01", "srt")],
         items: [{ key: "01", input: "t/01.srt", output: "C:/Obra/transcriptions/english/01.srt", state: "existed" }] };
      run.steps[2] = { ...run.steps[2], state: "ok", outputs: [out("videos", "01", "mp4")],
         items: [{ key: "01", input: "a/01.mp3", output: "C:/Obra/videos/01.mp4", state: "ok" }] };
      run.steps[3] = { ...run.steps[3], state: "failed", outputs: [],
         items: [{ key: "01", input: "C:/Obra/videos/01.mp4", output: "C:/Obra/videos/01.mp4", state: "failed" }] };
      return run;
   }

   it("al terminar: Ver videos abre la carpeta del último paso con salidas y hay carpeta base", async () => {
      render(PipelineRunView, { props: { tools: TOOLS, run: finishedRun("partial"), goBack: vi.fn() } });
      await flush();
      // El último paso (subtítulos) falló sin salidas: el resultado es el de Audio → Video.
      await fireEvent.click(screen.getByRole("button", { name: "Ver videos" }));
      expect(bridge.open_folder).toHaveBeenCalledWith("C:/Obra/videos/01.mp4");
      await fireEvent.click(screen.getByRole("button", { name: "Abrir carpeta base" }));
      expect(bridge.open_file).toHaveBeenCalledWith("C:/Obra");
   });

   it("cada paso terminado con salidas abre su carpeta; el que no tiene, no ofrece nada", async () => {
      render(PipelineRunView, { props: { tools: TOOLS, run: finishedRun(), goBack: vi.fn() } });
      await flush();
      const steps = within(screen.getByRole("list", { name: "Pasos" })).getAllByRole("listitem");
      await fireEvent.click(within(steps[1]).getByRole("button", { name: /^Abrir carpeta/ }));
      expect(bridge.open_folder).toHaveBeenCalledWith("C:/Obra/transcriptions/english/01.srt");
      expect(within(steps[3]).queryByRole("button", { name: /^Abrir carpeta/ })).toBeNull();
   });

   it("en la matriz, un archivo hecho o que ya estaba se abre con un clic; uno fallido no", async () => {
      render(PipelineRunView, { props: { tools: TOOLS, run: finishedRun(), goBack: vi.fn() } });
      await flush();
      const row = screen.getAllByRole("row")[1];
      await fireEvent.click(within(row).getByRole("button", { name: "Abrir 01.mp4" }));
      expect(bridge.open_file).toHaveBeenCalledWith("C:/Obra/videos/01.mp4");
      expect(within(row).getAllByRole("button").length).toBe(3); // ✓, =, ✓; el ✕ no es botón
      expect(within(row).getAllByRole("cell")[3].textContent.trim()).toBe("✕");
   });

   it("mientras corre no hay botones de resultados globales", async () => {
      emit("audiotools:pipeline:run", { run_id: "run-1", run: liveRun() });
      render(PipelineRunView, { props: { tools: TOOLS, run: null, goBack: vi.fn() } });
      await flush();
      expect(screen.queryByRole("button", { name: "Abrir carpeta base" })).toBeNull();
      expect(screen.queryByRole("button", { name: /^Ver (videos|resultado)/ })).toBeNull();
   });
});
