/**
 * audioToVideoOptions.js
 * ───────────────────────
 * Opciones de Audio→Video: lo que se guarda (`cfg`) y cómo se resuelven sus valores efectivos contra
 * lo que sabe codificar el backend (`caps` = appConfig.videoEncoding) y los encoders de esta PC. Lo
 * comparten la vista de la tool (cfg = persisted("audio_to_video_config")) y los pasos del Pipeline.
 *
 * `encoder: null` = "el mejor disponible": solo se guarda un encoder cuando el USUARIO lo elige.
 *
 * Fondo "slideshow" (backgroundMode): FPS y resolución propios (slideFps / slideResolution), así
 * cambiar de modo no pisa los del fondo fijo (1 fps basta con una imagen quieta; el movimiento
 * necesita 24 o más).
 */

export const A2V_DEFAULT_CFG = Object.freeze({
   encoder: null,
   fps: 1,
   crf: 23,
   preset: "medium",
   resolution: "1280x720",
   copyAudio: true,
   backgroundMode: "image",
   slideSeconds: 20,
   transitionSeconds: 1.5,
   motion: true,
   fit: "blur",
   slideFps: 30,
   slideResolution: "1920x1080",
});

export const BACKGROUND_MODES = [
   { value: "image", label: "Imagen fija" },
   { value: "slideshow", label: "Slideshow" },
];

export const FIT_OPTIONS = [
   { value: "blur", label: "Completa, fondo difuminado" },
   { value: "crop", label: "Recortada" },
];

/** Límites del slideshow (core/video_encoding.py) si el backend no los mandó. */
export const SLIDESHOW_FALLBACK = Object.freeze({
   min_fps: 24,
   seconds_range: [3, 600],
   transition_range: [0.5, 10],
   fits: ["blur", "crop"],
   defaults: { fps: 30, resolution: "1920x1080", slide_seconds: 20, transition_seconds: 1.5, motion: true, fit: "blur" },
});

const isNumber = (v) => typeof v === "number" && Number.isFinite(v);

/** El problema de las opciones del slideshow, o "" si valen (el backend lo vuelve a validar). */
export function slideshowProblem(cfg, ss = SLIDESHOW_FALLBACK) {
   const [smin, smax] = ss.seconds_range;
   const [tmin, tmax] = ss.transition_range;
   if (!isNumber(cfg.slideSeconds) || cfg.slideSeconds < smin || cfg.slideSeconds > smax) {
      return `Los segundos por imagen deben estar entre ${smin} y ${smax}.`;
   }
   if (!isNumber(cfg.transitionSeconds) || cfg.transitionSeconds < tmin || cfg.transitionSeconds > tmax) {
      return `El fundido debe durar entre ${tmin} y ${tmax} segundos.`;
   }
   if (cfg.transitionSeconds * 2 >= cfg.slideSeconds) return "El fundido debe durar menos de la mitad de cada imagen.";
   return "";
}

/**
 * @param {typeof A2V_DEFAULT_CFG} cfg
 * @param {any} caps  appConfig.videoEncoding
 * @param {{ available?: Record<string, boolean>, detecting?: boolean }} [machine]
 */
export function resolveAudioToVideo(cfg, caps, { available = { cpu: true }, detecting = false } = {}) {
   const isAvailable = (id) => available[id] === true;

   // Encoder: el guardado si sigue disponible; si no, el mejor disponible. Mientras se detecta
   // se muestra lo guardado (y no se puede ejecutar): así nunca "salta" de uno a otro al abrir.
   const saved = caps.encoders.some((e) => e.id === cfg.encoder) ? cfg.encoder : null;
   const encoder = detecting
      ? (saved ?? "cpu")
      : saved && isAvailable(saved)
        ? saved
        : (caps.encoder_priority.find(isAvailable) ?? "cpu");

   const presetOptions = caps.presets[encoder] ?? [];
   // Un preset de otro encoder (p4 con CPU) no vale: se usa el de por defecto del encoder.
   const preset = presetOptions.includes(cfg.preset) ? cfg.preset : (caps.default_presets[encoder] ?? "");
   const crf = Math.min(caps.quality_range[1], Math.max(caps.quality_range[0], cfg.crf));

   const ss = caps.slideshow ?? SLIDESHOW_FALLBACK;
   const slideshow = cfg.backgroundMode === "slideshow";
   // En slideshow solo valen los fps con los que el movimiento se ve suave.
   const fpsOptions = slideshow ? caps.fps.filter((f) => f >= ss.min_fps) : caps.fps;
   const pickResolution = (value, fallback) =>
      caps.resolutions.includes(value) ? value : caps.resolutions.includes(fallback) ? fallback : (caps.resolutions[0] ?? "1280x720");
   const fps = slideshow
      ? fpsOptions.includes(cfg.slideFps)
         ? cfg.slideFps
         : fpsOptions.includes(ss.defaults.fps)
           ? ss.defaults.fps
           : (fpsOptions[0] ?? ss.defaults.fps)
      : caps.fps.includes(cfg.fps)
        ? cfg.fps
        : (caps.fps[0] ?? 1);
   const resolution = slideshow
      ? pickResolution(cfg.slideResolution, ss.defaults.resolution)
      : pickResolution(cfg.resolution, "1280x720");
   const fit = ss.fits.includes(cfg.fit) ? cfg.fit : ss.defaults.fit;

   return {
      encoder,
      presetOptions,
      preset,
      fps,
      fpsOptions,
      resolution,
      crf,
      copyAudio: cfg.copyAudio,
      isAvailable,
      slideshow,
      slideSeconds: cfg.slideSeconds,
      transitionSeconds: cfg.transitionSeconds,
      motion: cfg.motion !== false,
      fit,
      slideshowProblem: slideshow ? slideshowProblem(cfg, ss) : "",
   };
}

/**
 * Las opciones del backend (AudioToVideoOptions) que salen de los valores efectivos, sin archivos ni
 * imágenes. Las del slideshow solo viajan en ese modo (las imágenes las agrega quien llama).
 */
export function audioToVideoBackendOptions(eff) {
   const options = {
      encoder: eff.encoder,
      fps: eff.fps,
      crf: eff.crf,
      preset: eff.preset,
      resolution: eff.resolution,
      copy_audio: eff.copyAudio,
   };
   if (eff.slideshow) {
      Object.assign(options, {
         background_mode: "slideshow",
         slide_seconds: eff.slideSeconds,
         transition_seconds: eff.transitionSeconds,
         motion: eff.motion,
         fit: eff.fit,
      });
   }
   return options;
}
