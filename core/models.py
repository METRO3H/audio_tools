import math
import re
from dataclasses import dataclass, field, fields
from pathlib import Path

from core.filenames import sanitize_name
from core.formats import output_formats
from core.jobs import job_id_from
from core import video_encoding
from core.network.remote_target import RemoteTarget, parse_target
from core.transcription import options as whisper_options


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _require_text(raw: dict, key: str) -> str:
    value = raw[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"La opción «{key}» debe ser un texto no vacío.")
    return value


def _optional_text(raw: dict, key: str) -> str | None:
    if raw.get(key) is None:
        return None
    return _require_text(raw, key)


@dataclass
class MergeAudioConfig:
    input_files: list[Path]
    output_file: Path


@dataclass
class MergeOptions:
    """
    Opciones de api.run_merge / api.plan_merge tal como llegan del frontend
    (claves snake_case). `from_dict` valida claves y tipos y levanta ValueError
    con un mensaje legible.

    file_paths     archivos a unir, en orden (mínimo 2)
    output_name    nombre de salida SIN extensión; se limpia para Windows (core/filenames.py)
    output_format  extensión de salida; debe ser válida para media_type (core/formats.py)
    media_type     "audio" | "video"
    durations      duración conocida de cada archivo (None/0 = desconocida: se lee con ffprobe)
    job_id         lo genera el frontend (ver core/jobs.py)

    La salida se escribe junto al primer archivo: Diverge la busca ahí.
    """

    file_paths: list[str]
    output_name: str
    output_format: str
    media_type: str = "audio"
    durations: list[float | None] | None = None
    job_id: str | None = None

    _REQUIRED = ("file_paths", "output_name", "output_format")

    @classmethod
    def from_dict(cls, raw) -> "MergeOptions":
        if not isinstance(raw, dict):
            raise ValueError("Las opciones deben ser un objeto.")

        known = {f.name for f in fields(cls)}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise ValueError("Opciones desconocidas: " + ", ".join(unknown))
        missing = [k for k in cls._REQUIRED if k not in raw]
        if missing:
            raise ValueError("Faltan opciones: " + ", ".join(missing))

        paths = raw["file_paths"]
        if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
            raise ValueError("La opción «file_paths» debe ser una lista de rutas.")
        if len(paths) < 2:
            raise ValueError("Se necesitan al menos 2 archivos para hacer un merge.")

        media_type = raw.get("media_type", "audio")
        if media_type not in ("audio", "video"):
            raise ValueError("La opción «media_type» debe ser «audio» o «video».")

        name = sanitize_name(_require_text(raw, "output_name"))
        if not name:
            raise ValueError("El nombre de salida no es válido: no queda nada tras quitar los caracteres no permitidos.")

        fmt = _require_text(raw, "output_format").strip().lower()
        if fmt not in output_formats(media_type):
            raise ValueError(
                f"El formato «{fmt}» no es válido para {media_type}. "
                f"Formatos admitidos: {', '.join(output_formats(media_type))}."
            )

        durations = raw.get("durations")
        if durations is not None:
            if not isinstance(durations, list) or len(durations) != len(paths):
                raise ValueError("La opción «durations» debe tener una duración por archivo.")
            if not all(d is None or (_is_number(d) and d >= 0) for d in durations):
                raise ValueError("Cada duración debe ser un número mayor o igual que 0 (o null si se desconoce).")

        if raw.get("job_id") is not None and job_id_from(raw) is None:
            raise ValueError("La opción «job_id» no es válida.")

        return cls(
            file_paths=list(paths),
            output_name=name,
            output_format=fmt,
            media_type=media_type,
            durations=list(durations) if durations is not None else None,
            job_id=job_id_from(raw),
        )

    def to_config(self) -> MergeAudioConfig:
        files = [Path(p) for p in self.file_paths]
        return MergeAudioConfig(
            input_files=files,
            output_file=files[0].parent / f"{self.output_name}.{self.output_format}",
        )


@dataclass
class DivergeAudioConfig:
    input_file: Path
    base_folder: Path        # carpeta base del proyecto (naming en modo audio)
    output_folder: Path      # carpeta real donde se escriben los segmentos
    interval_seconds: int
    output_format: str
    media_type: str = "audio"     # "audio" | "video"
    use_subfolder: bool = True


@dataclass
class DivergeOptions:
    """
    Opciones de api.run_diverge / api.plan_diverge tal como llegan del frontend
    (claves snake_case). `from_dict` valida claves y tipos y levanta ValueError
    con un mensaje legible; `to_config` resuelve el DivergeAudioConfig que usa
    la action.

    file_path         archivo fuente
    base_folder       carpeta base del proyecto (nombre de los segmentos en modo audio)
    segment_mode      "interval" (intervalo fijo) | "chapters" (los lee del archivo)
    interval_seconds  obligatorio en modo "interval"; debe ser None en modo "chapters"
    output_folder     SOLO con use_subfolder=False: carpeta donde se escribe
    output_format     por defecto, la extensión del archivo (stream copy)
    media_type        "audio" | "video"
    use_subfolder     True: la carpeta de salida se deduce (audio: base_folder; video:
                      la carpeta del archivo) y se escribe en audios|videos/parts
    duration_seconds  duración ya conocida; evita releerla con ffprobe (la usa el
                      preview; el run la omite y la lee del archivo)
    job_id            lo genera el frontend (ver core/jobs.py)
    """

    file_path: str
    base_folder: str
    segment_mode: str = "interval"
    interval_seconds: float | None = None
    output_folder: str | None = None
    output_format: str | None = None
    media_type: str = "audio"
    use_subfolder: bool = True
    duration_seconds: float | None = None
    job_id: str | None = None

    _REQUIRED = ("file_path", "base_folder")

    @classmethod
    def from_dict(cls, raw) -> "DivergeOptions":
        if not isinstance(raw, dict):
            raise ValueError("Las opciones deben ser un objeto.")

        known = {f.name for f in fields(cls)}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise ValueError("Opciones desconocidas: " + ", ".join(unknown))
        missing = [k for k in cls._REQUIRED if k not in raw]
        if missing:
            raise ValueError("Faltan opciones: " + ", ".join(missing))

        segment_mode = raw.get("segment_mode", "interval")
        if segment_mode not in ("interval", "chapters"):
            raise ValueError("La opción «segment_mode» debe ser «interval» o «chapters».")

        interval = raw.get("interval_seconds")
        if segment_mode == "interval":
            if not _is_number(interval) or interval <= 0:
                raise ValueError("La opción «interval_seconds» debe ser un número mayor que 0.")
        elif interval is not None:
            raise ValueError("«interval_seconds» no se usa en modo «chapters»; envía null.")

        media_type = raw.get("media_type", "audio")
        if media_type not in ("audio", "video"):
            raise ValueError("La opción «media_type» debe ser «audio» o «video».")

        use_subfolder = raw.get("use_subfolder", True)
        if not isinstance(use_subfolder, bool):
            raise ValueError("La opción «use_subfolder» debe ser verdadero o falso.")

        output_folder = _optional_text(raw, "output_folder")
        if use_subfolder and output_folder is not None:
            raise ValueError("«output_folder» solo se usa con use_subfolder=false; envía null.")
        if not use_subfolder and output_folder is None:
            raise ValueError("Falta «output_folder»: es obligatoria con use_subfolder=false.")

        duration = raw.get("duration_seconds")
        if duration is not None and (not _is_number(duration) or duration <= 0):
            raise ValueError("La opción «duration_seconds» debe ser un número mayor que 0.")

        if raw.get("job_id") is not None and job_id_from(raw) is None:
            raise ValueError("La opción «job_id» no es válida.")

        return cls(
            file_path=_require_text(raw, "file_path"),
            base_folder=_require_text(raw, "base_folder"),
            segment_mode=segment_mode,
            interval_seconds=interval,
            output_folder=output_folder,
            output_format=_optional_text(raw, "output_format"),
            media_type=media_type,
            use_subfolder=use_subfolder,
            duration_seconds=duration,
            job_id=job_id_from(raw),
        )

    def to_config(self) -> DivergeAudioConfig:
        input_file = Path(self.file_path)

        # Carpeta de salida "efectiva": con subcarpeta se deduce sola; sin ella, la elegida.
        if self.use_subfolder:
            output_folder = Path(self.base_folder) if self.media_type == "audio" else input_file.parent
        else:
            output_folder = Path(self.output_folder)

        output_format = self.output_format or input_file.suffix.lstrip(".").lower()
        if not output_format:
            raise ValueError("El archivo no tiene extensión: indica «output_format».")

        return DivergeAudioConfig(
            input_file=input_file,
            base_folder=Path(self.base_folder),
            output_folder=output_folder,
            interval_seconds=self.interval_seconds or 0,
            output_format=output_format,
            media_type=self.media_type,
            use_subfolder=self.use_subfolder,
        )


@dataclass
class AudioToVideoConfig:
    input_files:      list[Path]
    base_folder:      Path
    background_image: Path | None
    encoder:          str   = "cpu"       # cpu | nvidia | amd | intel
    fps:              int   = 1
    crf:              int   = 23
    preset:           str   = "medium"
    resolution:       str   = "1280x720"  # sin imagen o en slideshow: el tamaño del video
    copy_audio:       bool  = True
    # Fondo "slideshow" (background_images no vacía): ver core/actions/slideshow.py
    background_images:  list[Path] = field(default_factory=list)
    slide_seconds:      float = 20.0
    transition_seconds: float = 1.5
    motion:             bool  = True
    fit:                str   = "blur"

    @property
    def slideshow(self) -> bool:
        return bool(self.background_images)


def _whole_number(raw: dict, key: str, default: int) -> int:
    """Entero (los números de JS llegan como int o float con valor entero)."""
    value = raw.get(key, default)
    if not _is_number(value) or not float(value).is_integer():
        raise ValueError(f"La opción «{key}» debe ser un número entero.")
    return int(value)


# ── Validación común de las opciones de traducción (SRT, Chapters, Filenames) ──


def _check_option_keys(cls, raw) -> None:
    """Que sea un objeto, sin claves desconocidas y con las obligatorias (cls._REQUIRED)."""
    if not isinstance(raw, dict):
        raise ValueError("Las opciones deben ser un objeto.")
    known = {f.name for f in fields(cls)}
    unknown = sorted(set(raw) - known)
    if unknown:
        raise ValueError("Opciones desconocidas: " + ", ".join(unknown))
    missing = [k for k in cls._REQUIRED if k not in raw]
    if missing:
        raise ValueError("Faltan opciones: " + ", ".join(missing))


def _parse_llm_settings(raw: dict) -> tuple[str, int, int, float]:
    """(model sin espacios, n_gpu_layers, n_ctx, temperature), con los defaults 20/4096/0.3."""
    model = raw.get("model", "")
    if not isinstance(model, str) or not model.strip():
        raise ValueError("Selecciona un modelo.")
    n_gpu_layers = _whole_number(raw, "n_gpu_layers", 20)
    n_ctx = _whole_number(raw, "n_ctx", 4096)
    temperature = raw.get("temperature", 0.3)
    if not _is_number(temperature):
        raise ValueError("La opción «temperature» debe ser un número.")
    return model.strip(), n_gpu_layers, n_ctx, float(temperature)


def _check_text_options(raw: dict, keys: tuple[str, ...]) -> None:
    for key in keys:
        if not isinstance(raw.get(key, ""), str):
            raise ValueError(f"La opción «{key}» debe ser un texto.")


def _check_job_id(raw: dict) -> None:
    if raw.get("job_id") is not None and job_id_from(raw) is None:
        raise ValueError("La opción «job_id» no es válida.")


@dataclass
class AudioToVideoOptions:
    """
    Opciones de api.run_audio_to_video / api.plan_audio_to_video tal como llegan
    del frontend (claves snake_case). `from_dict` valida claves y valores contra
    core/video_encoding.py y levanta ValueError con un mensaje legible;
    `to_config` resuelve el AudioToVideoConfig que usa la action.

    file_paths        audios a convertir (mínimo 1); cada uno produce un video
    base_folder       carpeta base: los videos se escriben en <base_folder>/videos
    background_image  imagen de fondo; None = fondo negro con `resolution`
    background_mode   "image" (imagen fija o negro, lo de siempre) | "slideshow"
    background_images slideshow: las imágenes, en orden (mínimo 1); pasan con un fundido y un
                      zoom/paneo sutil. El video sale de `resolution` a `fps` (mínimo 24)
    slide_seconds     slideshow: segundos de cada imagen (SLIDESHOW_SECONDS_RANGE)
    transition_seconds  slideshow: duración del fundido (SLIDESHOW_TRANSITION_RANGE, < la mitad
                      de slide_seconds)
    motion            slideshow: zoom y paneo lentos (False = imágenes quietas, solo el fundido)
    fit               slideshow: "blur" (la imagen entera sobre un fondo difuminado de sí misma) o
                      "crop" (recortada para llenar el cuadro)
    encoder           cpu | nvidia | amd | intel
    fps               uno de video_encoding.FPS_OPTIONS
    crf               calidad 0-51 (menor es mejor; es el cq/qp en nvidia/amd/intel)
    preset            uno de video_encoding.PRESETS[encoder]; si falta, el de por defecto
    resolution        solo cuenta sin imagen; una de video_encoding.RESOLUTIONS
    copy_audio        True: copia el audio sin recodificar; False: AAC 192k
    durations         duración conocida de cada audio (None/0 = desconocida: se lee con ffprobe)
    job_id            lo genera el frontend (ver core/jobs.py)
    """

    file_paths: list[str]
    base_folder: str
    background_image: str | None = None
    encoder: str = "cpu"
    fps: int = 1
    crf: int = 23
    preset: str | None = None
    resolution: str = "1280x720"
    copy_audio: bool = True
    background_mode: str = "image"
    background_images: list[str] | None = None
    slide_seconds: float = 20.0
    transition_seconds: float = 1.5
    motion: bool = True
    fit: str = "blur"
    durations: list[float | None] | None = None
    job_id: str | None = None

    _REQUIRED = ("file_paths", "base_folder")

    @classmethod
    def from_dict(cls, raw) -> "AudioToVideoOptions":
        if not isinstance(raw, dict):
            raise ValueError("Las opciones deben ser un objeto.")

        known = {f.name for f in fields(cls)}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise ValueError("Opciones desconocidas: " + ", ".join(unknown))
        missing = [k for k in cls._REQUIRED if k not in raw]
        if missing:
            raise ValueError("Faltan opciones: " + ", ".join(missing))

        paths = raw["file_paths"]
        if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
            raise ValueError("La opción «file_paths» debe ser una lista de rutas.")
        if not paths:
            raise ValueError("Selecciona al menos un audio.")

        encoder = raw.get("encoder", "cpu")
        if encoder not in video_encoding.ENCODERS:
            raise ValueError(
                "La opción «encoder» debe ser una de: " + ", ".join(video_encoding.ENCODERS) + "."
            )

        fps = _whole_number(raw, "fps", 1)
        if fps not in video_encoding.FPS_OPTIONS:
            raise ValueError(
                "La opción «fps» debe ser una de: " + ", ".join(map(str, video_encoding.FPS_OPTIONS)) + "."
            )

        low, high = video_encoding.QUALITY_RANGE
        crf = _whole_number(raw, "crf", 23)
        if not low <= crf <= high:
            raise ValueError(f"La opción «crf» debe estar entre {low} y {high}.")

        presets = video_encoding.PRESETS[encoder]
        preset = raw.get("preset")
        if preset is None:
            preset = video_encoding.DEFAULT_PRESETS[encoder]
        elif preset not in presets:
            raise ValueError(
                f"El preset «{preset}» no existe para el encoder «{encoder}»; usa uno de: "
                + ", ".join(presets) + "."
            )

        resolution = raw.get("resolution", "1280x720")
        if resolution not in video_encoding.RESOLUTIONS:
            raise ValueError(
                "La opción «resolution» debe ser una de: " + ", ".join(video_encoding.RESOLUTIONS) + "."
            )

        copy_audio = raw.get("copy_audio", True)
        if not isinstance(copy_audio, bool):
            raise ValueError("La opción «copy_audio» debe ser verdadero o falso.")

        durations = raw.get("durations")
        if durations is not None:
            if (
                not isinstance(durations, list)
                or len(durations) != len(paths)
                or not all(d is None or (_is_number(d) and d >= 0) for d in durations)
            ):
                raise ValueError(
                    "La opción «durations» debe ser una lista con un número (o null) por cada archivo."
                )

        if raw.get("job_id") is not None and job_id_from(raw) is None:
            raise ValueError("La opción «job_id» no es válida.")

        slideshow = _parse_slideshow(raw, fps)

        return cls(
            file_paths=list(paths),
            base_folder=_require_text(raw, "base_folder"),
            background_image=_optional_text(raw, "background_image"),
            **slideshow,
            encoder=encoder,
            fps=fps,
            crf=crf,
            preset=preset,
            resolution=resolution,
            copy_audio=copy_audio,
            durations=durations,
            job_id=job_id_from(raw),
        )

    def to_config(self) -> AudioToVideoConfig:
        return AudioToVideoConfig(
            input_files=[Path(p) for p in self.file_paths],
            base_folder=Path(self.base_folder),
            background_image=Path(self.background_image) if self.background_image else None,
            encoder=self.encoder,
            fps=self.fps,
            crf=self.crf,
            preset=self.preset or video_encoding.DEFAULT_PRESETS[self.encoder],
            resolution=self.resolution,
            copy_audio=self.copy_audio,
            background_images=[Path(p) for p in (self.background_images or [])] if self.background_mode == "slideshow" else [],
            slide_seconds=self.slide_seconds,
            transition_seconds=self.transition_seconds,
            motion=self.motion,
            fit=self.fit,
        )


def _seconds(raw: dict, key: str, default: float, bounds: tuple[float, float]) -> float:
    value = raw.get(key, default)
    low, high = bounds
    if not _is_number(value) or not low <= value <= high:
        raise ValueError(f"La opción «{key}» debe ser un número entre {low:g} y {high:g}.")
    return float(value)


def _parse_slideshow(raw: dict, fps: int) -> dict:
    """Las opciones del fondo slideshow de Audio→Video (ver AudioToVideoOptions)."""
    mode = raw.get("background_mode", "image")
    if mode not in ("image", "slideshow"):
        raise ValueError("La opción «background_mode» debe ser «image» o «slideshow».")

    images = raw.get("background_images")
    if images is not None and (
        not isinstance(images, list) or not all(isinstance(p, str) and p.strip() for p in images)
    ):
        raise ValueError("La opción «background_images» debe ser una lista de rutas.")

    slide = _seconds(raw, "slide_seconds", 20.0, video_encoding.SLIDESHOW_SECONDS_RANGE)
    transition = _seconds(raw, "transition_seconds", 1.5, video_encoding.SLIDESHOW_TRANSITION_RANGE)
    motion = raw.get("motion", True)
    if not isinstance(motion, bool):
        raise ValueError("La opción «motion» debe ser verdadero o falso.")
    fit = raw.get("fit", "blur")
    if fit not in video_encoding.SLIDESHOW_FITS:
        raise ValueError("La opción «fit» debe ser una de: " + ", ".join(video_encoding.SLIDESHOW_FITS) + ".")

    if mode == "slideshow":
        if not images:
            raise ValueError("El slideshow necesita al menos una imagen.")
        if raw.get("background_image") is not None:
            raise ValueError("En modo slideshow las imágenes van en «background_images», no en «background_image».")
        if fps < video_encoding.SLIDESHOW_MIN_FPS:
            raise ValueError(
                f"El slideshow necesita al menos {video_encoding.SLIDESHOW_MIN_FPS} fps para que el movimiento se vea suave."
            )
        if transition * 2 >= slide:
            raise ValueError("El fundido debe durar menos de la mitad de lo que dura cada imagen.")

    return {
        "background_mode": mode,
        "background_images": list(images) if images else None,
        "slide_seconds": slide,
        "transition_seconds": transition,
        "motion": motion,
        "fit": fit,
    }


# ── Optimizar imagen ──────────────────────────────────────────────────────────

OPTIMIZE_IMAGE_KB_RANGE = (20, 10240)
OPTIMIZE_IMAGE_DEFAULT_KB = 200


@dataclass
class OptimizeImageOptions:
    """
    Opciones de api.run_optimize_image / api.plan_optimize_image (claves snake_case).

    file_paths  imágenes a optimizar (mínimo 1); cada una da '<nombre>_opt.jpg' junto al original,
                o se usa tal cual si ya pesa `max_kb` o menos
    max_kb      peso máximo deseado, en kb (OPTIMIZE_IMAGE_KB_RANGE); por defecto 200, el mismo
                límite que usa Audio→Video al detectar la imagen de fondo
    job_id      lo genera el frontend (ver core/jobs.py)
    """

    file_paths: list[str]
    max_kb: int = OPTIMIZE_IMAGE_DEFAULT_KB
    job_id: str | None = None

    _REQUIRED = ("file_paths",)

    @classmethod
    def from_dict(cls, raw) -> "OptimizeImageOptions":
        _check_option_keys(cls, raw)

        paths = raw["file_paths"]
        if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
            raise ValueError("La opción «file_paths» debe ser una lista de rutas.")
        if not paths:
            raise ValueError("Selecciona al menos una imagen.")

        low, high = OPTIMIZE_IMAGE_KB_RANGE
        max_kb = _whole_number(raw, "max_kb", OPTIMIZE_IMAGE_DEFAULT_KB)
        if not low <= max_kb <= high:
            raise ValueError(f"La opción «max_kb» debe estar entre {low} y {high}.")

        _check_job_id(raw)
        return cls(file_paths=list(paths), max_kb=max_kb, job_id=job_id_from(raw))

    @property
    def max_bytes(self) -> int:
        return self.max_kb * 1024


# ── Incrustar subtítulos ──────────────────────────────────────────────────────

EMBED_SUBTITLE_LANGUAGES = {
    "eng": "Inglés", "spa": "Español", "jpn": "Japonés", "chi": "Chino", "kor": "Coreano",
    "por": "Portugués", "fre": "Francés", "ger": "Alemán", "ita": "Italiano", "rus": "Ruso",
}
EMBED_SUBTITLES_DEFAULT_SUBFOLDER = "subtitled"
_SIMPLE_DRIVE = re.compile(r"^[A-Za-z]:")


def _simple_subfolder(raw, key: str, default: str) -> str:
    """Un solo nombre de carpeta (sin separadores ni rutas); vacío = `default`."""
    if raw is not None and not isinstance(raw, str):
        raise ValueError(f"La opción «{key}» debe ser un texto.")
    text = (raw or "").strip()
    if not text:
        return default
    if "/" in text or "\\" in text or _SIMPLE_DRIVE.match(text) or text in (".", ".."):
        raise ValueError(f"La opción «{key}» debe ser un solo nombre de carpeta, sin rutas.")
    clean = sanitize_name(text).rstrip(". ")
    if not clean:
        raise ValueError(f"La subcarpeta «{text}» no es un nombre válido.")
    return clean


@dataclass
class EmbedSubtitlesOptions:
    """
    Opciones de api.run_embed_subtitles / api.plan_embed_subtitles (claves snake_case).

    base_folder       carpeta base: los videos se escriben en <base_folder>/videos/<output_subfolder>
    pairs             [{"video": ruta, "subtitle": ruta}, ...] (mínimo 1): a cada video se le agrega
                      su subtítulo como pista soft (sin recodificar)
    language          código ISO 639-2 de la pista (EMBED_SUBTITLE_LANGUAGES); por defecto "eng"
    output_subfolder  un nombre de carpeta dentro de ./videos; vacío = "subtitled"
    durations         duración conocida de cada video (None/0 = se lee con ffprobe)
    job_id            lo genera el frontend (ver core/jobs.py)
    """

    base_folder: str
    pairs: list[dict]
    language: str = "eng"
    output_subfolder: str = EMBED_SUBTITLES_DEFAULT_SUBFOLDER
    durations: list[float | None] | None = None
    job_id: str | None = None

    _REQUIRED = ("base_folder", "pairs")

    @classmethod
    def from_dict(cls, raw) -> "EmbedSubtitlesOptions":
        _check_option_keys(cls, raw)

        pairs = raw["pairs"]
        if not isinstance(pairs, list) or not all(
            isinstance(p, dict)
            and set(p) == {"video", "subtitle"}
            and all(isinstance(p[k], str) and p[k].strip() for k in ("video", "subtitle"))
            for p in pairs
        ):
            raise ValueError("La opción «pairs» debe ser una lista de {video, subtitle} con rutas.")
        if not pairs:
            raise ValueError("Selecciona al menos un video con su subtítulo.")

        language = raw.get("language", "eng")
        if language not in EMBED_SUBTITLE_LANGUAGES:
            raise ValueError(
                "La opción «language» debe ser una de: " + ", ".join(EMBED_SUBTITLE_LANGUAGES) + "."
            )

        durations = raw.get("durations")
        if durations is not None and (
            not isinstance(durations, list)
            or len(durations) != len(pairs)
            or not all(d is None or (_is_number(d) and d >= 0) for d in durations)
        ):
            raise ValueError(
                "La opción «durations» debe ser una lista con un número (o null) por cada video."
            )

        _check_job_id(raw)
        return cls(
            base_folder=_require_text(raw, "base_folder"),
            pairs=[{"video": p["video"], "subtitle": p["subtitle"]} for p in pairs],
            language=language,
            output_subfolder=_simple_subfolder(
                raw.get("output_subfolder"), "output_subfolder", EMBED_SUBTITLES_DEFAULT_SUBFOLDER
            ),
            durations=durations,
            job_id=job_id_from(raw),
        )


@dataclass
class TranscribeConfig:
    input_file:               Path
    base_folder:              Path
    total_duration:           float
    model_size:               str
    device:                   str
    compute_type:             str
    output_subfolder:         str
    beam_size:                int   = 5
    language:                 str   = "ja"
    vad_filter:               bool  = True
    condition_on_previous_text: bool = False
    word_timestamps:          bool  = True
    initial_prompt:           str   = ""
    output_format:            str   = "srt"


def _choice(raw: dict, key: str, allowed, default):
    value = raw.get(key, default)
    if value not in allowed:
        raise ValueError(f"La opción «{key}» debe ser una de: " + ", ".join(map(str, allowed)) + ".")
    return value


def _flag(raw: dict, key: str, default: bool) -> bool:
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"La opción «{key}» debe ser verdadero o falso.")
    return value


@dataclass
class TranscribeOptions:
    """
    Opciones de api.run_transcribe / api.plan_transcribe tal como llegan del frontend
    (claves snake_case). `from_dict` valida claves y valores contra
    core/transcription/options.py y levanta ValueError con un mensaje legible;
    `to_configs` produce la configuración por archivo que usan los runners.

    file_paths                  audios a transcribir (mínimo 1)
    base_folder                 carpeta base: las salidas van a <base>/transcriptions/<subcarpeta>
    model_size                  uno de MODEL_SIZES; con target remoto, el nombre de un modelo del
                                mediador (que es quien conoce su lista)
    device / compute_type       uno de DEVICES y uno de COMPUTE_TYPES[device]
    beam_size                   uno de BEAM_SIZES
    language                    uno de LANGUAGES (código: ja, zh)
    vad_filter, condition_on_previous_text, word_timestamps   interruptores de faster-whisper
    initial_prompt              texto que guía la transcripción ("" = ninguno)
    output_format               uno de OUTPUT_FORMATS
    output_subfolder            UN nombre de carpeta; vacío o ausente = la del idioma. Tras `from_dict`
                                es siempre texto ya resuelto y saneado (ver resolve_subfolder)
    target                      {"mode": "local"} | {"mode": "remote", "host", "port"} (ver
                                core/network/remote_target.py); tras `from_dict` es None (local) o un
                                RemoteTarget
    durations                   duración conocida de cada audio (None/0 = desconocida: se lee con ffprobe)
    job_id                      lo genera el frontend (ver core/jobs.py)
    """

    file_paths: list[str]
    base_folder: str
    model_size: str = whisper_options.DEFAULTS["model_size"]
    device: str = whisper_options.DEFAULTS["device"]
    compute_type: str = whisper_options.DEFAULTS["compute_type"]
    beam_size: int = whisper_options.DEFAULTS["beam_size"]
    language: str = whisper_options.DEFAULTS["language"]
    vad_filter: bool = whisper_options.DEFAULTS["vad_filter"]
    condition_on_previous_text: bool = whisper_options.DEFAULTS["condition_on_previous_text"]
    word_timestamps: bool = whisper_options.DEFAULTS["word_timestamps"]
    initial_prompt: str = ""
    output_format: str = whisper_options.DEFAULTS["output_format"]
    output_subfolder: str | None = None
    target: RemoteTarget | None = None
    durations: list[float | None] | None = None
    job_id: str | None = None

    _REQUIRED = ("file_paths", "base_folder")

    @classmethod
    def from_dict(cls, raw) -> "TranscribeOptions":
        if not isinstance(raw, dict):
            raise ValueError("Las opciones deben ser un objeto.")

        known = {f.name for f in fields(cls)}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise ValueError("Opciones desconocidas: " + ", ".join(unknown))
        missing = [k for k in cls._REQUIRED if k not in raw]
        if missing:
            raise ValueError("Faltan opciones: " + ", ".join(missing))

        paths = raw["file_paths"]
        if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
            raise ValueError("La opción «file_paths» debe ser una lista de rutas.")
        if not paths:
            raise ValueError("Selecciona al menos un audio.")

        target = parse_target(raw.get("target"))

        # Con un mediador remoto, la lista de modelos es la suya (externa a este proyecto): solo se
        # exige un nombre. En local, uno de los conocidos.
        model_size = raw.get("model_size", whisper_options.DEFAULTS["model_size"])
        if target is None:
            model_size = _choice(raw, "model_size", whisper_options.MODEL_SIZES, model_size)
        elif not isinstance(model_size, str) or not model_size.strip():
            raise ValueError("La opción «model_size» debe ser el nombre de un modelo.")

        device = _choice(raw, "device", whisper_options.DEVICES, whisper_options.DEFAULTS["device"])
        compute_type = raw.get("compute_type", whisper_options.DEFAULTS["compute_type"])
        if compute_type not in whisper_options.COMPUTE_TYPES[device]:
            raise ValueError(
                f"La opción «compute_type» debe ser una de: "
                + ", ".join(whisper_options.COMPUTE_TYPES[device])
                + f" (para el dispositivo «{device}»)."
            )

        beam_size = raw.get("beam_size", whisper_options.DEFAULTS["beam_size"])
        if not _is_number(beam_size) or not float(beam_size).is_integer() or int(beam_size) not in whisper_options.BEAM_SIZES:
            raise ValueError(
                "La opción «beam_size» debe ser uno de: " + ", ".join(map(str, whisper_options.BEAM_SIZES)) + "."
            )

        language = _choice(raw, "language", whisper_options.LANGUAGES, whisper_options.DEFAULTS["language"])
        output_format = _choice(
            raw, "output_format", whisper_options.OUTPUT_FORMATS, whisper_options.DEFAULTS["output_format"]
        )

        initial_prompt = raw.get("initial_prompt", "")
        if not isinstance(initial_prompt, str):
            raise ValueError("La opción «initial_prompt» debe ser un texto.")

        subfolder = raw.get("output_subfolder")
        if subfolder is not None and not isinstance(subfolder, str):
            raise ValueError("La opción «output_subfolder» debe ser un texto.")

        durations = raw.get("durations")
        if durations is not None:
            if (
                not isinstance(durations, list)
                or len(durations) != len(paths)
                or not all(d is None or (_is_number(d) and d >= 0) for d in durations)
            ):
                raise ValueError(
                    "La opción «durations» debe ser una lista con un número (o null) por cada archivo."
                )

        if raw.get("job_id") is not None and job_id_from(raw) is None:
            raise ValueError("La opción «job_id» no es válida.")

        return cls(
            file_paths=list(paths),
            base_folder=_require_text(raw, "base_folder"),
            model_size=model_size.strip(),
            device=device,
            compute_type=compute_type,
            beam_size=int(beam_size),
            language=language,
            vad_filter=_flag(raw, "vad_filter", whisper_options.DEFAULTS["vad_filter"]),
            condition_on_previous_text=_flag(
                raw, "condition_on_previous_text", whisper_options.DEFAULTS["condition_on_previous_text"]
            ),
            word_timestamps=_flag(raw, "word_timestamps", whisper_options.DEFAULTS["word_timestamps"]),
            initial_prompt=initial_prompt,
            output_format=output_format,
            output_subfolder=whisper_options.resolve_subfolder(subfolder, language),
            target=target,
            durations=durations,
            job_id=job_id_from(raw),
        )

    def to_configs(self, durations: list[float]) -> list["TranscribeConfig"]:
        """Una configuración por archivo; `durations` (una por archivo) alimenta el progreso."""
        return [
            TranscribeConfig(
                input_file=Path(path),
                base_folder=Path(self.base_folder),
                total_duration=duration,
                model_size=self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                output_subfolder=self.output_subfolder,
                beam_size=self.beam_size,
                language=self.language,
                vad_filter=self.vad_filter,
                condition_on_previous_text=self.condition_on_previous_text,
                word_timestamps=self.word_timestamps,
                initial_prompt=self.initial_prompt,
                output_format=self.output_format,
            )
            for path, duration in zip(self.file_paths, durations)
        ]


_TRANSLATE_DRIVE = re.compile(r"^[A-Za-z]:")
_TRANSLATE_SUBFOLDER_HELP = (
    "La opción «output_subfolder» debe ser un solo nombre de carpeta (sin \\ o / ni rutas)."
)


def _resolve_translate_subfolder(raw: str | None) -> str:
    """
    Mismo saneamiento que transcription.options.resolve_subfolder (un solo nombre de carpeta,
    sin separadores ni rutas — de lo contrario «../../x» escribiría fuera de la carpeta base),
    pero con un default fijo ("english": Translate siempre traduce A inglés, no hay un idioma
    de destino que mapear como hace Transcribe). No se comparte el mismo helper porque ese
    recibe un código de idioma y busca su nombre en LANGUAGES; acá no hay nada que buscar.
    """
    text = (raw or "").strip()
    if not text:
        return "english"
    if "/" in text or "\\" in text or _TRANSLATE_DRIVE.match(text) or text in (".", ".."):
        raise ValueError(_TRANSLATE_SUBFOLDER_HELP)
    clean = sanitize_name(text).rstrip(". ")
    if not clean:
        raise ValueError(f"La subcarpeta «{text}» no es un nombre válido.")
    return clean


@dataclass
class TranslateOptions:
    """
    Opciones de api.run_translate / api.plan_translate (traducción de .srt) tal como llegan del
    frontend (claves snake_case). `from_dict` valida claves y valores y levanta ValueError con un
    mensaje legible.

    file_paths            .srt a traducir, en orden (mínimo 1); deben pertenecer a la misma obra,
                           ya que título/work_info se generan una sola vez para toda la corrida
    base_folder            carpeta base: las salidas van a <base>/transcriptions/<subcarpeta>
    output_subfolder       UN nombre de carpeta; vacío o ausente = "english" (ver
                           _resolve_translate_subfolder). Tras `from_dict` es siempre texto ya
                           resuelto y saneado
    raw_title               título original (opcional); se traduce una vez para toda la corrida
    raw_publisher_info      ficha/descripción del publisher (opcional); genera el work_info
    base_prompt             prompt de traducción (del idioma elegido)
    glossary                glosario fijo del idioma (se inyecta en el prompt final)
    model                   nombre del modelo .gguf; con target remoto, uno de la lista del
                           mediador (que es quien la conoce); en local, no se valida contra
                           una lista fija (list_translation_models() escanea el disco)
    n_gpu_layers / n_ctx     enteros; los defaults de config.py son letra muerta hoy (la UI
                           siempre manda un valor), así que no se tratan como opcionales
    temperature             float
    source_language          idioma de origen (carpeta de core/translation/prompts/); no se valida
                           contra una lista fija acá (esa carpeta es dinámica, la lee
                           list_prompt_languages() del lado del backend; el frontend ya restringe
                           la selección a esa lista)
    target                  {"mode": "local"} | {"mode": "remote", "host", "port"} (ver
                           core/network/remote_target.py); tras `from_dict` es None (local) o un
                           RemoteTarget
    job_id                  lo genera el frontend (ver core/jobs.py)
    """

    file_paths: list[str]
    base_folder: str
    output_subfolder: str = "english"
    raw_title: str = ""
    raw_publisher_info: str = ""
    base_prompt: str = ""
    glossary: str = ""
    model: str = ""
    n_gpu_layers: int = 20
    n_ctx: int = 4096
    temperature: float = 0.3
    source_language: str = ""
    target: RemoteTarget | None = None
    job_id: str | None = None

    _REQUIRED = ("file_paths", "base_folder")

    @classmethod
    def from_dict(cls, raw) -> "TranslateOptions":
        _check_option_keys(cls, raw)

        paths = raw["file_paths"]
        if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
            raise ValueError("La opción «file_paths» debe ser una lista de rutas.")
        if not paths:
            raise ValueError("Selecciona al menos un .srt.")

        target = parse_target(raw.get("target"))
        model, n_gpu_layers, n_ctx, temperature = _parse_llm_settings(raw)
        _check_text_options(raw, ("raw_title", "raw_publisher_info", "base_prompt", "glossary", "source_language"))
        _check_job_id(raw)

        return cls(
            file_paths=list(paths),
            base_folder=_require_text(raw, "base_folder"),
            output_subfolder=_resolve_translate_subfolder(raw.get("output_subfolder")),
            raw_title=raw.get("raw_title", ""),
            raw_publisher_info=raw.get("raw_publisher_info", ""),
            base_prompt=raw.get("base_prompt", ""),
            glossary=raw.get("glossary", ""),
            model=model,
            n_gpu_layers=n_gpu_layers,
            n_ctx=n_ctx,
            temperature=temperature,
            source_language=raw.get("source_language", ""),
            target=target,
            job_id=job_id_from(raw),
        )


@dataclass
class ChaptersOptions:
    """
    Opciones de api.run_translate_chapters / api.plan_translate_chapters.

    A diferencia de TranslateOptions (SRT), correr este job NO escribe nada en disco: solo
    traduce los títulos de los capítulos de cada archivo y arma una vista previa editable. Lo
    que se termina escribiendo (y recién ahí, en los archivos originales, sin copia ni carpeta
    nueva) lo decide api.apply_translated_chapters, después de que el usuario confirma o edita
    esa vista previa. Por eso acá no hay output_subfolder ni nada de rutas de salida — ver
    core/translation/chapters_action.py para la forma de la vista previa en sí.

    file_paths          archivos de video/audio con capítulos embebidos (mínimo 1); se traducen
                        en fila, con UN work_info generado para todos (se asume que pertenecen
                        a la misma obra — misma idea que title/work_info en TranslateOptions)
    raw_publisher_info    ficha/descripción del publisher (opcional); genera el work_info
    base_prompt          prompt de traducción
    glossary             glosario fijo del idioma
    model / n_gpu_layers / n_ctx / temperature     igual que TranslateOptions
    target                igual que TranslateOptions
    job_id
    """

    file_paths: list[str]
    raw_publisher_info: str = ""
    base_prompt: str = ""
    glossary: str = ""
    model: str = ""
    n_gpu_layers: int = 20
    n_ctx: int = 4096
    temperature: float = 0.3
    target: RemoteTarget | None = None
    job_id: str | None = None

    _REQUIRED = ("file_paths",)

    @classmethod
    def from_dict(cls, raw) -> "ChaptersOptions":
        _check_option_keys(cls, raw)

        paths = raw["file_paths"]
        if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
            raise ValueError("La opción «file_paths» debe ser una lista de rutas.")
        if not paths:
            raise ValueError("Selecciona al menos un archivo.")

        target = parse_target(raw.get("target"))
        model, n_gpu_layers, n_ctx, temperature = _parse_llm_settings(raw)
        _check_text_options(raw, ("raw_publisher_info", "base_prompt", "glossary"))
        _check_job_id(raw)

        return cls(
            file_paths=list(paths),
            raw_publisher_info=raw.get("raw_publisher_info", ""),
            base_prompt=raw.get("base_prompt", ""),
            glossary=raw.get("glossary", ""),
            model=model,
            n_gpu_layers=n_gpu_layers,
            n_ctx=n_ctx,
            temperature=temperature,
            target=target,
            job_id=job_id_from(raw),
        )


@dataclass
class FilenamesOptions:
    """
    Opciones de api.run_translate_filenames_preview. Igual que ChaptersOptions: correr esto NO
    renombra nada — arma una vista previa (nombres traducidos, editables) para que el usuario
    confirme o edite antes de que api.apply_filename_renames renombre de verdad.

    files              resultado de scan_filenames_folder (ya con needs_translation resuelto —
                       la detección de idioma no usa IA y es instantánea, así que no hace falta
                       volver a escanear acá; solo se valida la forma mínima)
    raw_publisher_info / base_prompt / glossary / model / n_gpu_layers / n_ctx / temperature /
    target / job_id     igual que ChaptersOptions
    """

    files: list[dict]
    raw_publisher_info: str = ""
    base_prompt: str = ""
    glossary: str = ""
    model: str = ""
    n_gpu_layers: int = 20
    n_ctx: int = 4096
    temperature: float = 0.3
    target: RemoteTarget | None = None
    job_id: str | None = None

    _REQUIRED = ("files",)

    @classmethod
    def from_dict(cls, raw) -> "FilenamesOptions":
        _check_option_keys(cls, raw)

        files = raw["files"]
        if not isinstance(files, list) or not all(isinstance(f, dict) and isinstance(f.get("path"), str) for f in files):
            raise ValueError("La opción «files» debe ser una lista de resultados de scan_filenames_folder.")
        if not files:
            raise ValueError("No hay archivos para traducir — escaneá una carpeta primero.")

        target = parse_target(raw.get("target"))
        model, n_gpu_layers, n_ctx, temperature = _parse_llm_settings(raw)
        _check_text_options(raw, ("raw_publisher_info", "base_prompt", "glossary"))
        _check_job_id(raw)

        return cls(
            files=list(files),
            raw_publisher_info=raw.get("raw_publisher_info", ""),
            base_prompt=raw.get("base_prompt", ""),
            glossary=raw.get("glossary", ""),
            model=model,
            n_gpu_layers=n_gpu_layers,
            n_ctx=n_ctx,
            temperature=temperature,
            target=target,
            job_id=job_id_from(raw),
        )
