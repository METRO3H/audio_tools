/**
 * transcribeOptions.js
 * ─────────────────────
 * Opciones de Transcribe: lo que se guarda (`cfg`) y cómo se resuelven sus valores efectivos contra
 * lo que sabe hacer el backend (`caps` = appConfig.transcription). Lo comparten la vista de la tool
 * (cfg = persisted("transcribe_config")) y los pasos del Pipeline (cfg = parámetros del paso).
 *
 * `null` en cfg = "el valor por defecto del backend" (core/transcription/options.py): solo se guarda
 * lo que el USUARIO elige, así que un valor recordado nunca queda atrapado por haber sido el defecto
 * de otra época. `outputSubfolder: ""` = "la carpeta del idioma".
 */

export const TRANSCRIBE_DEFAULT_CFG = Object.freeze({
   modelSize: null,
   device: null,
   computeType: null,
   beamSize: null,
   language: null,
   vadFilter: null,
   conditionOnPrev: null,
   wordTimestamps: null,
   initialPrompt: null,
   outputFormat: null,
   outputSubfolder: "",
});

// Nombres de carpeta que versiones anteriores guardaban como "la del idioma".
const LEGACY_DEFAULT_FOLDERS = ["default", "ja", "zh", "auto", "korean", "spanish", "english", "japanese", "chinese"];

const isBool = (value, fallback) => (typeof value === "boolean" ? value : fallback);

/** El prompt inicial efectivo (no cambia el plan: se resuelve aparte para no replanificar por teclas). */
export function resolveInitialPrompt(cfg, caps) {
   return typeof cfg.initialPrompt === "string" ? cfg.initialPrompt : (caps.defaults.initial_prompt ?? "");
}

/**
 * Copia de cfg SIN el prompt. Leer solo estas claves dentro de un $derived hace que escribir el
 * prompt no recalcule (ni vuelva a pedir) el plan.
 */
export function planCfg(cfg) {
   const out = {};
   for (const key of Object.keys(TRANSCRIBE_DEFAULT_CFG)) if (key !== "initialPrompt") out[key] = cfg[key];
   return out;
}

/**
 * Valores efectivos. Lo guardado que ya no sirva se resuelve aquí sin tocar lo guardado.
 * @param {typeof TRANSCRIBE_DEFAULT_CFG} cfg
 * @param {any} caps  appConfig.transcription
 * @param {{ remote?: boolean, remoteModels?: string[] | null }} [where]
 *        remote: se usa un mediador; remoteModels: sus modelos (null = todavía no se conocen)
 */
export function resolveTranscribe(cfg, caps, { remote = false, remoteModels = null } = {}) {
   const defaults = caps.defaults;

   const device = caps.devices.includes(cfg.device) ? cfg.device : defaults.device;
   const computeOptions = caps.compute_types[device] ?? [];
   // El compute type guardado vale solo para los dispositivos que lo admiten: al pasar a CPU se
   // usa uno de CPU, y al volver a CUDA reaparece el que había.
   const computeType = computeOptions.includes(cfg.computeType)
      ? cfg.computeType
      : computeOptions.includes(defaults.compute_type)
        ? defaults.compute_type
        : (computeOptions[0] ?? "");
   const beamSize = caps.beam_sizes.includes(cfg.beamSize) ? cfg.beamSize : defaults.beam_size;
   const outputFormat = caps.output_formats.includes(cfg.outputFormat) ? cfg.outputFormat : defaults.output_format;
   const vadFilter = isBool(cfg.vadFilter, defaults.vad_filter);
   const conditionOnPrev = isBool(cfg.conditionOnPrev, defaults.condition_on_previous_text);
   const wordTimestamps = isBool(cfg.wordTimestamps, defaults.word_timestamps);
   const initialPrompt = resolveInitialPrompt(cfg, caps);

   // Idioma: el guardado puede ser el código (ja) o, en versiones viejas, el nombre (chinese).
   const language =
      (
         caps.languages.find((l) => l.code === cfg.language) ??
         caps.languages.find((l) => l.label === cfg.language) ??
         caps.languages.find((l) => l.code === defaults.language)
      )?.code ?? "";
   const languageLabel = caps.languages.find((l) => l.code === language)?.label ?? "";

   // Subcarpeta que escribió el usuario ("" = la del idioma).
   const subfolderInput = LEGACY_DEFAULT_FOLDERS.includes(cfg.outputSubfolder) ? "" : (cfg.outputSubfolder ?? "");

   // Modelo: con un mediador remoto, el de su lista (sin tocar lo guardado para el uso local).
   const modelOptions = remote && remoteModels ? remoteModels : caps.model_sizes;
   const modelSize = remote
      ? modelOptions.includes(cfg.modelSize)
         ? cfg.modelSize
         : (modelOptions[0] ?? "")
      : caps.model_sizes.includes(cfg.modelSize)
        ? cfg.modelSize
        : defaults.model_size;

   return {
      device,
      computeOptions,
      computeType,
      beamSize,
      outputFormat,
      vadFilter,
      conditionOnPrev,
      wordTimestamps,
      initialPrompt,
      language,
      languageLabel,
      subfolderInput,
      modelOptions,
      modelSize,
   };
}

/** Las opciones del backend (TranscribeOptions) que salen de los valores efectivos, sin archivos ni destino. */
export function transcribeBackendOptions(eff) {
   return {
      model_size: eff.modelSize,
      device: eff.device,
      compute_type: eff.computeType,
      beam_size: eff.beamSize,
      language: eff.language,
      vad_filter: eff.vadFilter,
      condition_on_previous_text: eff.conditionOnPrev,
      word_timestamps: eff.wordTimestamps,
      output_format: eff.outputFormat,
      output_subfolder: eff.subfolderInput.trim() || null,
   };
}
