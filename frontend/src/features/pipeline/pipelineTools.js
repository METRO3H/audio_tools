/**
 * pipelineTools.js
 * ─────────────────
 * Lo que el editor del Pipeline necesita de cada tool, sin componentes: los ajustes de su formulario
 * (`ui`, la misma forma que guarda la vista de la tool) y cómo pasan a los parámetros del backend
 * (`params`, la forma de su *Options). Los puertos y la validación vienen del backend
 * (get_pipeline_catalog / validate_pipeline); aquí no se repiten.
 *
 * Reutiliza la lógica de las tools (transcribeOptions.js, audioToVideoOptions.js...): un paso del
 * pipeline se configura igual que la tool, con sus mismos valores efectivos.
 */

import { persistentConfig } from "@shared/services/persistentConfig.js";
import {
   TRANSCRIBE_DEFAULT_CFG,
   resolveInitialPrompt,
   resolveTranscribe,
   transcribeBackendOptions,
} from "@transcribe/transcribeOptions.js";
import { A2V_DEFAULT_CFG, audioToVideoBackendOptions, resolveAudioToVideo } from "@audio-to-video/audioToVideoOptions.js";
import { OPTIMIZE_DEFAULT_CFG } from "@optimize-image/optimizeImageOptions.js";

export const SCHEMA_VERSION = 1;

export const TOOL_ICONS = {
   translate_filenames: "🔤",
   transcribe: "📝",
   translate: "🌐",
   optimize_image: "🖼️",
   audio_to_video: "🎬",
   embed_subtitles: "💬",
};

export const KIND_LABELS = { audio: "audio", video: "video", image: "imagen", subtitle: "subtítulos" };
export const KIND_ICONS = { audio: "🎵", video: "🎞️", image: "🖼️", subtitle: "💬" };

/** Reglas de las fuentes, por tipo (mismas que core/pipeline/model.py::SOURCE_RULES). */
export const SOURCE_RULES = {
   audio: [
      { value: "voice", label: "Voz: audios/noSe o SEなし (o audios)" },
      { value: "final", label: "Final: audios/se o SEあり (o audios)" },
      { value: "all", label: "Todos: audios" },
      { value: "folder", label: "Otra carpeta…" },
   ],
   video: [
      { value: "videos", label: "videos" },
      { value: "folder", label: "Otra carpeta…" },
   ],
   image: [
      { value: "images", label: "La más liviana de images" },
      { value: "all", label: "Todas las de images" },
      { value: "folder", label: "Otra carpeta…" },
   ],
   subtitle: [{ value: "folder", label: "Carpeta…" }],
};

/**
 * Las fuentes de subtítulos solo tienen la regla "folder": en el editor se eligen con estas carpetas
 * habituales (o una a mano, con CUSTOM_FOLDER). La primera es la de una fuente nueva.
 */
export const SUBTITLE_FOLDERS = [
   { value: "transcriptions/english", label: "Traducidos: transcriptions/english" },
   { value: "transcriptions/japanese", label: "Transcripciones: transcriptions/japanese" },
];
export const CUSTOM_FOLDER = "__custom";

/**
 * `picked` (una ruta absoluta elegida con el diálogo) relativa a la carpeta base `base`:
 * { folder } o { error }. Sin distinguir mayúsculas ni el tipo de barra (Windows).
 */
export function relativeFolder(base, picked) {
   const norm = (p) => String(p ?? "").replace(/\\/g, "/").replace(/\/+$/, "");
   const b = norm(base);
   const p = norm(picked);
   if (!b) return { error: "Elige primero una carpeta base (en el inicio)." };
   if (p.toLowerCase() === b.toLowerCase()) return { error: "Esa es la carpeta base: elige una carpeta dentro de ella." };
   if (!p.toLowerCase().startsWith(b.toLowerCase() + "/")) {
      return { error: `La carpeta tiene que estar dentro de la carpeta base (${b}).` };
   }
   return { folder: p.slice(b.length + 1) };
}

export const STEP_STATE_LABELS = {
   pending: "Pendiente",
   running: "En curso",
   awaiting: "Esperando confirmación",
   ok: "Listo",
   warning: "Listo, con aviso",
   partial: "Parcial",
   skipped: "Omitido",
   failed: "Falló",
   blocked: "Bloqueado",
   cancelled: "Cancelado",
};

export const RUN_STATE_LABELS = {
   running: "En curso",
   ok: "Terminado",
   warning: "Terminado, con avisos",
   partial: "Terminado a medias",
   failed: "Con fallos",
   cancelled: "Cancelado",
};

// ── Tiempos de una ejecución ───────────────────────────────────────────────────

/**
 * Segundos que lleva (o llevó) un paso, según los `started_at`/`finished_at` del runner (epoch en
 * segundos). Un paso en curso se mide hasta `nowSeconds`; uno que nunca arrancó, o que no tiene
 * fin registrado sin estar en curso, da null.
 */
export function stepSeconds(step, nowSeconds) {
   if (step?.started_at == null) return null;
   const end = step.finished_at ?? (step.state === "running" ? nowSeconds : null);
   return end == null ? null : Math.max(0, end - step.started_at);
}

/** La suma de los tiempos de los pasos (null si ninguno arrancó). Al reanudar no cuenta la espera. */
export function runSeconds(run, nowSeconds) {
   const times = (run?.steps ?? []).map((s) => stepSeconds(s, nowSeconds)).filter((t) => t != null);
   return times.length ? times.reduce((a, b) => a + b, 0) : null;
}

/** "8s", "3m 05s", "1h 02m". */
export function formatRunTime(seconds) {
   const total = Math.max(0, Math.round(seconds));
   const h = Math.floor(total / 3600);
   const m = Math.floor((total % 3600) / 60);
   const s = total % 60;
   if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
   if (m > 0) return `${m}m ${String(s).padStart(2, "0")}s`;
   return `${s}s`;
}

const clone = (value) => JSON.parse(JSON.stringify(value));

// ── Ajustes (ui) por tool ──────────────────────────────────────────────────────

const TRANSLATE_DEFAULT_UI = Object.freeze({
   sourceLanguage: "japanese",
   outputSubfolder: "english",
   settings: { selectedModel: "", nGpuLayers: 20, nCtx: 4096, temperature: 0.3 },
});

// Traducir nombres: idioma (prompt de nombres + glosario), modelo y si se piden los nombres antes
// de renombrar (por defecto no: renombra solo y sigue).
const FILENAMES_DEFAULT_UI = Object.freeze({
   sourceLanguage: "japanese",
   confirm: false,
   settings: { selectedModel: "", nGpuLayers: 20, nCtx: 4096, temperature: 0.3 },
});

/** Las tools que solo pueden ir como primer paso (core/pipeline/registry.py::FIRST_ONLY_TOOLS). */
export const FIRST_ONLY_TOOLS = new Set(["translate_filenames"]);

const DEFAULT_UI = {
   translate_filenames: FILENAMES_DEFAULT_UI,
   transcribe: TRANSCRIBE_DEFAULT_CFG,
   audio_to_video: A2V_DEFAULT_CFG,
   optimize_image: OPTIMIZE_DEFAULT_CFG,
   embed_subtitles: { language: "eng" },
   translate: TRANSLATE_DEFAULT_UI,
};

/** Mezcla lo guardado sobre los defaults, solo con las claves conocidas y del mismo tipo. */
function merged(defaults, saved) {
   const out = clone(defaults);
   if (!saved || typeof saved !== "object") return out;
   for (const key of Object.keys(defaults)) {
      if (!(key in saved)) continue;
      const d = defaults[key];
      const v = saved[key];
      if (v === undefined) continue;
      if (d === null || v === null || typeof d === typeof v) {
         out[key] = d && typeof d === "object" && !Array.isArray(d) ? merged(d, v) : clone(v);
      }
   }
   return out;
}

/**
 * Los ajustes con los que arranca un paso nuevo: una COPIA de lo último que se usó en la tool (sus
 * claves de localStorage), o los valores por defecto.
 */
export function initialUi(tool) {
   switch (tool) {
      case "transcribe":
         return merged(TRANSCRIBE_DEFAULT_CFG, persistentConfig.get("transcribe_config"));
      case "audio_to_video":
         return merged(A2V_DEFAULT_CFG, persistentConfig.get("audio_to_video_config"));
      case "optimize_image":
         return merged(OPTIMIZE_DEFAULT_CFG, persistentConfig.get("optimize_image_config"));
      case "embed_subtitles": {
         const saved = persistentConfig.get("embed_subtitles_config") ?? {};
         return merged(DEFAULT_UI.embed_subtitles, { language: saved.language });
      }
      case "translate": {
         const lang = persistentConfig.get("translate_srt_config") ?? {};
         const local = persistentConfig.get("translate_srt_local_config") ?? {};
         return merged(TRANSLATE_DEFAULT_UI, {
            sourceLanguage: lang.selectedLanguage || TRANSLATE_DEFAULT_UI.sourceLanguage,
            outputSubfolder: lang.outputSubfolder || TRANSLATE_DEFAULT_UI.outputSubfolder,
            settings: local,
         });
      }
      case "translate_filenames": {
         const lang = persistentConfig.get("translate_filenames_config") ?? {};
         const local = persistentConfig.get("translate_filenames_local_config") ?? {};
         return merged(FILENAMES_DEFAULT_UI, {
            sourceLanguage: lang.selectedLanguage || FILENAMES_DEFAULT_UI.sourceLanguage,
            settings: local,
         });
      }
      default:
         return {};
   }
}

/** Ajustes a partir de los parámetros del backend (plantillas que llegan sin `ui`, como la de referencia). */
export function uiFromParams(tool, params = {}) {
   switch (tool) {
      case "transcribe":
         return merged(TRANSCRIBE_DEFAULT_CFG, {
            modelSize: params.model_size ?? null,
            device: params.device ?? null,
            computeType: params.compute_type ?? null,
            beamSize: params.beam_size ?? null,
            language: params.language ?? null,
            vadFilter: params.vad_filter ?? null,
            conditionOnPrev: params.condition_on_previous_text ?? null,
            wordTimestamps: params.word_timestamps ?? null,
            initialPrompt: params.initial_prompt ?? null,
            outputFormat: params.output_format ?? null,
            outputSubfolder: params.output_subfolder ?? "",
         });
      case "audio_to_video": {
         // En slideshow, fps y resolución son los del slideshow (los del fondo fijo quedan por defecto).
         const slideshow = params.background_mode === "slideshow";
         return merged(A2V_DEFAULT_CFG, {
            encoder: params.encoder ?? null,
            fps: slideshow ? undefined : params.fps,
            crf: params.crf,
            preset: params.preset ?? A2V_DEFAULT_CFG.preset,
            resolution: slideshow ? undefined : params.resolution,
            copyAudio: params.copy_audio,
            backgroundMode: slideshow ? "slideshow" : "image",
            slideFps: slideshow ? params.fps : undefined,
            slideResolution: slideshow ? params.resolution : undefined,
            slideSeconds: params.slide_seconds,
            transitionSeconds: params.transition_seconds,
            motion: params.motion,
            fit: params.fit,
         });
      }
      case "optimize_image":
         return merged(OPTIMIZE_DEFAULT_CFG, { maxKb: params.max_kb });
      case "embed_subtitles":
         return merged(DEFAULT_UI.embed_subtitles, { language: params.language });
      case "translate":
         return merged(TRANSLATE_DEFAULT_UI, {
            sourceLanguage: params.source_language,
            outputSubfolder: params.output_subfolder,
            settings: {
               selectedModel: params.model,
               nGpuLayers: params.n_gpu_layers,
               nCtx: params.n_ctx,
               temperature: params.temperature,
            },
         });
      case "translate_filenames":
         return merged(FILENAMES_DEFAULT_UI, {
            sourceLanguage: params.source_language,
            confirm: params.confirm,
            settings: {
               selectedModel: params.model,
               nGpuLayers: params.n_gpu_layers,
               nCtx: params.n_ctx,
               temperature: params.temperature,
            },
         });
      default:
         return {};
   }
}

/**
 * Los parámetros del backend que salen de los ajustes, con los mismos valores efectivos que usaría
 * la tool. `caps` = { transcription, videoEncoding } de appConfig.
 */
export function paramsFromUi(tool, ui, caps, { remote = false } = {}) {
   switch (tool) {
      case "transcribe": {
         const eff = resolveTranscribe(ui, caps.transcription, { remote, remoteModels: null });
         return { ...transcribeBackendOptions(eff), initial_prompt: resolveInitialPrompt(ui, caps.transcription) };
      }
      case "audio_to_video": {
         // Sin encoder elegido = "el mejor disponible", que se decide al ejecutar en esta PC.
         // El encoder elegido se respeta tal cual (el editor ya muestra cuáles tiene esta PC).
         const available = ui.encoder ? { cpu: true, [ui.encoder]: true } : { cpu: true };
         const eff = resolveAudioToVideo(ui, caps.videoEncoding, { available });
         const params = audioToVideoBackendOptions(eff);
         if (ui.encoder == null) {
            params.encoder = null;
            params.preset = null;
         }
         return params;
      }
      case "optimize_image":
         return { max_kb: ui.maxKb };
      case "embed_subtitles":
         return { language: ui.language };
      case "translate":
         return {
            source_language: ui.sourceLanguage,
            output_subfolder: (ui.outputSubfolder ?? "").trim() || "english",
            model: ui.settings.selectedModel,
            n_gpu_layers: ui.settings.nGpuLayers,
            n_ctx: ui.settings.nCtx,
            temperature: ui.settings.temperature,
         };
      case "translate_filenames":
         return {
            source_language: ui.sourceLanguage,
            model: ui.settings.selectedModel,
            n_gpu_layers: ui.settings.nGpuLayers,
            n_ctx: ui.settings.nCtx,
            temperature: ui.settings.temperature,
            confirm: !!ui.confirm,
         };
      default:
         return {};
   }
}

/** Un resumen corto de los ajustes de un paso, para la tarjeta del editor. */
export function summarize(tool, params = {}) {
   switch (tool) {
      case "transcribe":
         return [params.model_size, params.language, params.output_format && `.${params.output_format}`].filter(Boolean).join(" · ");
      case "translate":
         return [params.model || "sin modelo", params.source_language, `→ ${params.output_subfolder || "english"}`].join(" · ");
      case "audio_to_video":
         return [
            params.background_mode === "slideshow" ? `slideshow ${params.slide_seconds ?? 20} s/imagen` : "imagen fija",
            params.encoder ?? "mejor encoder",
            `${params.fps ?? 1} fps`,
         ].join(" · ");
      case "optimize_image":
         return `≤ ${params.max_kb ?? 200} kb`;
      case "embed_subtitles":
         return [params.language, "en el propio video"].join(" · ");
      case "translate_filenames":
         return [params.model || "sin modelo", params.source_language, params.confirm ? "pide confirmación" : "renombra solo"].join(" · ");
      default:
         return "";
   }
}

// ── Plantillas ────────────────────────────────────────────────────────────────

const ID_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/;

/** Un id válido para el backend (minúsculas, números, - o _), único entre `taken`. */
export function uniqueId(base, taken) {
   let slug = String(base ?? "")
      .normalize("NFD")
      .replace(/[̀-ͯ]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 24);
   if (!ID_RE.test(slug)) slug = "x";
   let candidate = slug;
   for (let i = 2; taken.has(candidate); i++) candidate = `${slug}-${i}`.slice(0, 32);
   return candidate;
}

export function allIds(template) {
   return new Set([...template.sources.map((s) => s.id), ...template.steps.map((s) => s.id)]);
}

export function emptyTemplate(name = "Nuevo pipeline") {
   return { schema_version: SCHEMA_VERSION, id: uniqueId(name, new Set()), name, sources: [], steps: [] };
}

/** Prepara una plantilla para el editor: cada paso con sus `ui` (desde params si no los tiene). */
export function forEditing(template) {
   const t = clone(template);
   for (const step of t.steps) {
      if (!step.ui || !Object.keys(step.ui).length) step.ui = uiFromParams(step.tool, step.params);
   }
   return t;
}

export function newSource(template, kind) {
   const rule = SOURCE_RULES[kind][0].value;
   return {
      id: uniqueId(kind, allIds(template)),
      label: `Fuente de ${KIND_LABELS[kind]}`,
      kind,
      rule,
      folder: rule === "folder" ? (kind === "subtitle" ? SUBTITLE_FOLDERS[0].value : "") : undefined,
   };
}

export function newStep(template, tool) {
   return {
      id: uniqueId(tool, allIds(template)),
      tool,
      label: "",
      target: "local",
      on_existing: "skip",
      inputs: {},
      params: {},
      ui: initialUi(tool),
   };
}

/** Lo que se le envía al backend: params recalculados desde los ajustes; sin claves vacías de más. */
export function forSaving(template, caps) {
   const t = clone(template);
   t.sources = t.sources.map((s) => {
      const out = { id: s.id, label: s.label, kind: s.kind, rule: s.rule };
      if (s.rule === "folder") out.folder = s.folder ?? "";
      return out;
   });
   t.steps = t.steps.map((s) => ({
      ...s,
      params: paramsFromUi(s.tool, s.ui, caps, { remote: s.target === "remote" }),
      inputs: Object.fromEntries(Object.entries(s.inputs).filter(([, ref]) => !!ref)),
   }));
   return t;
}

/**
 * Las conexiones posibles para una entrada de un paso: fuentes del mismo tipo y pasos ANTERIORES
 * cuya salida es de ese tipo. `tools` = catálogo del backend indexado por id.
 */
export function producersFor(template, stepIndex, port, tools) {
   const options = template.sources
      .filter((s) => s.kind === port.kind)
      .map((s) => ({ value: `source:${s.id}`, label: `Fuente: ${s.label}` }));
   template.steps.slice(0, stepIndex).forEach((s, i) => {
      const out = tools[s.tool]?.output;
      if (out?.kind === port.kind) {
         options.push({ value: `step:${s.id}`, label: `${i + 1}. ${s.label || tools[s.tool].label} → ${out.label}` });
      }
   });
   return options;
}

/** Mover un paso deja inválidas las conexiones a pasos que ahora van después: se quitan. */
export function moveStep(template, index, delta) {
   const to = index + delta;
   if (to < 0 || to >= template.steps.length) return template;
   const steps = [...template.steps];
   [steps[index], steps[to]] = [steps[to], steps[index]];
   const before = new Set();
   for (const step of steps) {
      for (const [port, ref] of Object.entries(step.inputs)) {
         if (ref?.startsWith("step:") && !before.has(ref.slice(5))) delete step.inputs[port];
      }
      before.add(step.id);
   }
   return { ...template, steps };
}

/** Quitar un paso o una fuente desconecta lo que dependía de él. */
export function removeNode(template, kind, id) {
   const ref = `${kind}:${id}`;
   const t = {
      ...template,
      sources: kind === "source" ? template.sources.filter((s) => s.id !== id) : template.sources,
      steps: kind === "step" ? template.steps.filter((s) => s.id !== id) : template.steps,
   };
   for (const step of t.steps) {
      for (const [port, r] of Object.entries(step.inputs)) if (r === ref) delete step.inputs[port];
   }
   return t;
}

/** ¿Hay algún paso que necesite parámetros al ejecutar (título/info de Translate, info de Traducir nombres)? */
export function needsRunParams(template) {
   return template.steps.some((s) => s.tool === "translate" || s.tool === "translate_filenames");
}

/** ¿Hace falta el título de la obra? Solo lo usa Translate (.srt). */
export function needsTitle(template) {
   return template.steps.some((s) => s.tool === "translate");
}

/**
 * Agrega un paso: al final, salvo los que solo pueden ir primero (Traducir nombres), que van al
 * principio. Devuelve la plantilla nueva.
 */
export function insertStep(template, step) {
   const steps = FIRST_ONLY_TOOLS.has(step.tool) ? [step, ...template.steps] : [...template.steps, step];
   return { ...template, steps };
}
