// El paso «Traducir nombres» del Pipeline: sus ajustes, dónde se agrega, la vista previa y la
// confirmación de nombres en la vista de ejecución.
import { render, screen, cleanup, fireEvent, within } from "@testing-library/svelte";
import { tick } from "svelte";
import { vi, describe, it, expect, beforeEach, afterEach } from "vitest";

const bridge = vi.hoisted(() => {
   const fns = {};
   return new Proxy(fns, { get: (target, key) => (target[key] ??= vi.fn()) });
});
vi.mock("@shared/services/bridge.svelte.js", () => ({ bridge }));

import PipelineEditor from "@pipeline/PipelineEditor.svelte";
import PipelineLaunch from "@pipeline/PipelineLaunch.svelte";
import PipelineRunView from "@pipeline/PipelineRunView.svelte";
import { pipelineState } from "@pipeline/pipelineState.svelte.js";
import {
   forEditing,
   initialUi,
   insertStep,
   needsRunParams,
   needsTitle,
   newStep,
   paramsFromUi,
   summarize,
   uiFromParams,
} from "@pipeline/pipelineTools.js";
import { appConfig } from "@shared/state/config.svelte.js";
import { progress } from "@shared/state/progress.svelte.js";
import { TRANSCRIBE_CAPS } from "./transcribeCaps.js";
import { CATALOG, TOOLS, VIDEO_CAPS, runSnapshot } from "./pipelineFixtures.js";

const CAPS = { transcription: TRANSCRIBE_CAPS, videoEncoding: VIDEO_CAPS };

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
   bridge.validate_pipeline.mockResolvedValue({ issues: [] });
   bridge.list_prompt_languages.mockResolvedValue(["japanese"]);
   bridge.list_translation_models.mockResolvedValue(["m.gguf"]);
});
afterEach(() => {
   cleanup();
   vi.useRealTimers();
});

const RENAME_PARAMS = { source_language: "japanese", model: "m.gguf", n_gpu_layers: 20, n_ctx: 4096, temperature: 0.3, confirm: false };

function withRename(params = RENAME_PARAMS) {
   const t = structuredClone(CATALOG.default_template);
   t.steps.unshift({ id: "nombres", tool: "translate_filenames", label: "", target: "local", on_existing: "skip", inputs: {}, params, ui: {} });
   return t;
}

// ── pipelineTools ─────────────────────────────────────────────────────────────

describe("pipelineTools: Traducir nombres", () => {
   it("los ajustes van y vuelven de los parámetros; pedir confirmación arranca apagado", () => {
      expect(initialUi("translate_filenames").confirm).toBe(false);
      const ui = uiFromParams("translate_filenames", { ...RENAME_PARAMS, confirm: true, model: "x.gguf" });
      expect(paramsFromUi("translate_filenames", ui, CAPS)).toEqual({ ...RENAME_PARAMS, confirm: true, model: "x.gguf" });
      expect(paramsFromUi("translate_filenames", initialUi("translate_filenames"), CAPS).confirm).toBe(false);
   });

   it("arranca con el idioma y el modelo que se usaron en la tool", () => {
      localStorage.setItem("translate_filenames_config", JSON.stringify({ selectedLanguage: "chinese" }));
      localStorage.setItem("translate_filenames_local_config", JSON.stringify({ selectedModel: "y.gguf" }));
      const ui = initialUi("translate_filenames");
      expect(ui.sourceLanguage).toBe("chinese");
      expect(ui.settings.selectedModel).toBe("y.gguf");
   });

   it("el resumen dice si pide confirmación", () => {
      expect(summarize("translate_filenames", RENAME_PARAMS)).toBe("m.gguf · japanese · renombra solo");
      expect(summarize("translate_filenames", { ...RENAME_PARAMS, confirm: true })).toContain("pide confirmación");
   });

   it("se agrega al principio; las demás tools, al final", () => {
      const t = forEditing(CATALOG.default_template);
      const first = insertStep(t, newStep(t, "translate_filenames"));
      expect(first.steps[0].tool).toBe("translate_filenames");
      const last = insertStep(t, newStep(t, "optimize_image"));
      expect(last.steps.at(-1).tool).toBe("optimize_image");
   });

   it("pide la info del publisher al ejecutar, pero el título solo si hay Translate", () => {
      const onlyRename = { steps: [{ tool: "translate_filenames" }] };
      expect(needsRunParams(onlyRename)).toBe(true);
      expect(needsTitle(onlyRename)).toBe(false);
      expect(needsTitle(withRename())).toBe(true);
   });
});

// ── Editor ────────────────────────────────────────────────────────────────────

const lastValidated = () => bridge.validate_pipeline.mock.calls.at(-1)?.[0];

async function openSteps() {
   await fireEvent.click(screen.getByRole("tab", { name: /^Pasos/ }));
   await flush();
}

describe("PipelineEditor: Traducir nombres", () => {
   it("agregarlo lo pone primero y deja de ofrecerse; no tiene «Omitir lo ya hecho»", async () => {
      render(PipelineEditor, { props: { template: forEditing(CATALOG.default_template), tools: TOOLS, goBack: vi.fn(), onLaunch: vi.fn() } });
      await openSteps();
      const group = screen.getByRole("group", { name: "Agregar paso" });
      await fireEvent.click(within(group).getByRole("button", { name: /Traducir nombres de archivo/ }));
      await settle();
      const sent = lastValidated();
      expect(sent.steps[0]).toMatchObject({ tool: "translate_filenames", inputs: {} });
      expect(sent.steps[0].params.confirm).toBe(false);
      expect(within(group).queryByRole("button", { name: /Traducir nombres de archivo/ })).toBeNull();
      const card = screen.getByRole("article", { name: /^Paso 1:/ });
      expect(within(card).queryByRole("group", { name: /Qué hacer con lo ya hecho/ })).toBeNull();
      expect(within(card).getByRole("group", { name: /Dónde se ejecuta/ })).toBeTruthy();
   });

   it("en sus opciones se enciende «Pedir confirmación» y queda en los parámetros", async () => {
      render(PipelineEditor, { props: { template: forEditing(withRename()), tools: TOOLS, goBack: vi.fn(), onLaunch: vi.fn() } });
      await openSteps();
      const card = screen.getByRole("article", { name: /^Paso 1:/ });
      await fireEvent.click(within(card).getByRole("button", { name: "Opciones…" }));
      await flush();
      const dialog = screen.getByRole("dialog");
      const toggle = within(dialog).getByRole("switch", { name: "Pedir confirmación antes de renombrar" });
      expect(toggle.getAttribute("aria-checked")).toBe("false");
      await fireEvent.click(toggle);
      await settle();
      expect(lastValidated().steps[0].params.confirm).toBe(true);
   });
});

// ── Lanzar ────────────────────────────────────────────────────────────────────

describe("PipelineLaunch: Traducir nombres", () => {
   function launch(template, info) {
      bridge.preview_pipeline.mockResolvedValue({
         sources: { voz: { id: "voz", folder: "audios", files: [], error: null } },
         steps: { nombres: { inputs: {}, outputs: 4, unmatched: [], will_skip: null, empty: false, ...info } },
         issues: [],
      });
      render(PipelineLaunch, { props: { template: forEditing(template), tools: TOOLS, goBack: vi.fn(), onEdit: vi.fn(), onStarted: vi.fn() } });
   }

   it("dice cuántos nombres va a traducir", async () => {
      launch(withRename(), { to_translate: 2 });
      await settle();
      expect(screen.getByText(/2 nombre\(s\) para traducir/)).toBeTruthy();
   });

   it("sin Translate pide solo la info del publisher", async () => {
      const t = withRename();
      t.steps = t.steps.slice(0, 1);
      launch(t, { to_translate: 0 });
      await settle();
      expect(screen.queryByLabelText("Título de la obra")).toBeNull();
      expect(screen.getByLabelText("Info del publisher (opcional)")).toBeTruthy();
      expect(screen.getByText(/ya están en inglés/)).toBeTruthy();
   });
});

// ── Confirmación en la ejecución ──────────────────────────────────────────────

describe("PipelineRunView: confirmar nombres", () => {
   function awaitingRun(approval) {
      const run = runSnapshot({ template: withRename({ ...RENAME_PARAMS, confirm: true }), current_step: "nombres" });
      run.steps.unshift({
         id: "nombres", attempt: 1, state: "awaiting", message: "Revisa los nombres traducidos y confirma para seguir.",
         items: [], outputs: [], job_id: "pl-1-nombres-1", started_at: 1, finished_at: null, warning: null, approval,
      });
      return run;
   }

   const APPROVAL = [
      { key: "あ", old: "あ", new: "Track One", files: ["あ.mp3", "あ.mp3"], conflict: null },
      { key: "い", old: "い", new: "Same", files: ["い.mp3"], conflict: "Otro nombre también se traduce como «Same»." },
   ];

   it("muestra la propuesta editable y manda lo elegido", async () => {
      bridge.approve_pipeline_renames.mockResolvedValue({ ok: true });
      emit("audiotools:pipeline:run", { run_id: "run-1", run: awaitingRun(APPROVAL) });
      render(PipelineRunView, { props: { tools: TOOLS, run: null, goBack: vi.fn() } });
      await flush();
      expect(screen.getAllByText("Esperando confirmación", { exact: false }).length).toBeGreaterThan(0);
      expect(screen.getByText(APPROVAL[1].conflict)).toBeTruthy();
      // El que tiene conflicto arranca desmarcado.
      expect(screen.getByRole("checkbox", { name: "Renombrar い" }).checked).toBe(false);
      await fireEvent.input(screen.getByRole("textbox", { name: "Nombre nuevo para あ" }), { target: { value: "  First  " } });
      await fireEvent.click(screen.getByRole("button", { name: "Renombrar 1 y seguir" }));
      await flush();
      expect(bridge.approve_pipeline_renames).toHaveBeenCalledWith("run-1", [
         { key: "あ", new: "First", apply: true },
         { key: "い", new: "Same", apply: false },
      ]);
   });

   it("«Seguir sin renombrar» manda todo sin aplicar; un rechazo se muestra", async () => {
      bridge.approve_pipeline_renames.mockResolvedValue({ error: "Esa ejecución no está esperando una confirmación." });
      emit("audiotools:pipeline:run", { run_id: "run-1", run: awaitingRun(APPROVAL) });
      render(PipelineRunView, { props: { tools: TOOLS, run: null, goBack: vi.fn() } });
      await flush();
      await fireEvent.click(screen.getByRole("button", { name: "Seguir sin renombrar" }));
      await flush();
      const decisions = bridge.approve_pipeline_renames.mock.calls[0][1];
      expect(decisions.every((d) => d.apply === false)).toBe(true);
      expect(screen.getByRole("alert").textContent).toContain("no está esperando");
   });

   it("una ejecución guardada en espera (que no está en vivo) no ofrece confirmar", async () => {
      const run = { ...awaitingRun(APPROVAL), state: "cancelled" };
      render(PipelineRunView, { props: { tools: TOOLS, run, goBack: vi.fn() } });
      await flush();
      expect(screen.queryByRole("button", { name: "Seguir sin renombrar" })).toBeNull();
   });
});
