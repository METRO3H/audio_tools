"""
core/pipeline/registry.py
-------------------------
Lo que el pipeline sabe de cada tool, y NADA más: sus puertos, cómo convertir artefactos +
parámetros en las opciones de su API pública, y cómo leer su plan (qué entrada produce qué salida).
No reimplementa ninguna lógica de las tools: los nombres y rutas de salida salen siempre de su
`plan_X`.

Artefacto: un archivo que circula entre pasos, con su `key` (la identidad de la pista: el nombre
del archivo de la fuente, sin extensión). Una salida hereda la key de la entrada de la que sale
(según el plan), así que un .srt traducido conserva la key del audio sin SFX del que vino, y se
puede emparejar con el video hecho del audio con SFX del mismo nombre.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from core.transcription import options as whisper_options


def file_key(path: str | Path) -> str:
    return Path(path).stem.casefold()


@dataclass(frozen=True)
class Artifact:
    path: str
    kind: str
    key: str
    attrs: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"path": self.path, "kind": self.kind, "key": self.key, "attrs": dict(self.attrs)}

    @classmethod
    def from_dict(cls, raw: dict) -> "Artifact":
        return cls(str(raw["path"]), str(raw["kind"]), str(raw["key"]), dict(raw.get("attrs") or {}))


@dataclass(frozen=True)
class Port:
    name: str
    label: str
    kind: str
    many: bool = True
    required: bool = True
    formats: tuple[str, ...] | None = None  # extensiones aceptadas (sin punto) para subtítulos

    def to_dict(self) -> dict:
        return {
            "name": self.name, "label": self.label, "kind": self.kind, "many": self.many,
            "required": self.required, "formats": list(self.formats) if self.formats else None,
        }


@dataclass(frozen=True)
class PlanItem:
    """Una fila del plan de una tool: qué entrada produce qué salida."""
    input: str
    output: str
    raw: dict  # la fila tal como la devolvió plan_X (para comprobaciones propias de la tool)
    needs_work: bool = True  # False = la tool no va a escribir nada para esta fila


@dataclass
class Context:
    """Lo que un paso necesita además de sus entradas y parámetros."""
    base_folder: str
    target: dict | None = None           # destino ya resuelto ({"mode": "local"} | remoto con host/port)
    run_params: dict = field(default_factory=dict)
    host: Any = None                      # ver runner.ToolHost (None en la validación estática)


@dataclass(frozen=True)
class ToolDescriptor:
    id: str
    label: str
    inputs: tuple[Port, ...]
    output: Port
    primary: str                          # puerto cuyas keys heredan las salidas
    plan_method: str
    run_method: str
    build: Callable[[dict, dict, Context], dict]
    plan_items: Callable[[dict], list[PlanItem]]
    output_attrs: Callable[[dict], dict]
    is_complete: Callable[[PlanItem, Any], bool]
    remote: str | None = None             # "whisper" | "translation" | None
    output_dir: Callable[[dict], str | None] = lambda params: None
    run_params: tuple[str, ...] = ()      # parámetros que se piden al ejecutar
    static_check: Callable[[dict], list[str]] = lambda params: []
    # Puertos que cambian según los parámetros: {puerto: {"required": bool, "many": bool}}.
    port_rules: Callable[[dict], dict] = lambda params: {}

    def port(self, name: str) -> Port | None:
        return next((p for p in self.inputs if p.name == name), None)

    def ports_for(self, params: dict) -> tuple[Port, ...]:
        """Los puertos de entrada con los ajustes que dependen de los parámetros del paso."""
        rules = self.port_rules(params or {})
        out = []
        for p in self.inputs:
            r = rules.get(p.name)
            out.append(Port(p.name, p.label, p.kind, r.get("many", p.many), r.get("required", p.required), p.formats) if r else p)
        return tuple(out)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "label": self.label, "inputs": [p.to_dict() for p in self.inputs],
            "output": self.output.to_dict(), "remote": self.remote, "run_params": list(self.run_params),
        }


# ── Comprobaciones de "salida completa" ─────────────────────────────────────────


def _nonempty(path: str) -> bool:
    p = Path(path)
    return p.is_file() and p.stat().st_size > 0


def _srt_complete(path: str) -> bool:
    if not _nonempty(path):
        return False
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return False
    return "-->" in text


def _subtitle_complete(item: PlanItem, host) -> bool:
    if item.output.lower().endswith((".srt", ".vtt")):
        return _srt_complete(item.output)
    return _nonempty(item.output)


def _has_subtitles(item: PlanItem, host) -> bool:
    """Incrustar subtítulos modifica el video en su sitio: está hecho si el video ya tiene la pista."""
    if not _nonempty(item.output) or host is None:
        return False
    try:
        return bool(host.has_subtitles(Path(item.output)))
    except Exception:  # noqa: BLE001 - ilegible = incompleto
        return False


def _duration_matches(item: PlanItem, host) -> bool:
    """El video existe y dura lo mismo que su entrada (±2 s o ±2 %): no quedó a medias."""
    if not _nonempty(item.output) or host is None:
        return False
    expected = item.raw.get("duration") or 0
    try:
        actual = float(host.duration(Path(item.output)))
    except Exception:  # noqa: BLE001 - ilegible = incompleto
        return False
    if expected <= 0:
        return actual > 0
    return abs(actual - expected) <= max(2.0, expected * 0.02)


# ── Helpers ────────────────────────────────────────────────────────────────────


def _paths(inputs: dict, port: str) -> list[str]:
    return [a.path for a in inputs.get(port, [])]


def _simple_items(plan: dict) -> list[PlanItem]:
    return [PlanItem(f["path"], f["output"], f) for f in plan.get("files", [])]


def _target(ctx: Context) -> dict:
    return ctx.target or {"mode": "local"}


# ── Descriptores ───────────────────────────────────────────────────────────────


def _build_optimize(inputs, params, ctx):
    return {"file_paths": _paths(inputs, "image"), "max_kb": params.get("max_kb", 200)}


def _optimize_items(plan):
    return [PlanItem(f["path"], f["output"], f, needs_work=f.get("action") == "optimize") for f in plan.get("files", [])]


OPTIMIZE_IMAGE = ToolDescriptor(
    id="optimize_image",
    label="Optimizar imagen",
    inputs=(Port("image", "Imagen", "image"),),
    output=Port("image", "Imagen optimizada", "image"),
    primary="image",
    plan_method="plan_optimize_image",
    run_method="run_optimize_image",
    build=_build_optimize,
    plan_items=_optimize_items,
    output_attrs=lambda params: {},
    # La tool ya decide sola qué reutilizar: una fila sin trabajo está hecha por definición.
    is_complete=lambda item, host: (not item.needs_work) or _nonempty(item.output),
)


_A2V_PARAMS = (
    "encoder", "fps", "crf", "preset", "resolution", "copy_audio",
    "background_mode", "slide_seconds", "transition_seconds", "motion", "fit",
)


def _a2v_slideshow(params: dict) -> bool:
    return params.get("background_mode") == "slideshow"


def _build_a2v(inputs, params, ctx):
    opts = {k: params[k] for k in _A2V_PARAMS if k in params and params[k] is not None}
    if params.get("encoder") is None:
        # "El mejor disponible": se decide al ejecutar, en esta PC.
        opts["encoder"] = ctx.host.best_encoder() if ctx.host is not None else "cpu"
        opts.pop("preset", None)  # el preset guardado puede no valer para ese encoder
    images = _paths(inputs, "image")
    if _a2v_slideshow(params):
        # Slideshow: todas las imágenes, en el orden de la fuente (alfabético).
        return {"file_paths": _paths(inputs, "audio"), "base_folder": ctx.base_folder,
                "background_image": None, "background_images": images, **opts}
    if len(images) > 1:
        raise ValueError("La imagen de fondo debe ser una sola, y la fuente trae varias (¿querías el slideshow?).")
    return {
        "file_paths": _paths(inputs, "audio"),
        "base_folder": ctx.base_folder,
        "background_image": images[0] if images else None,
        **opts,
    }


AUDIO_TO_VIDEO = ToolDescriptor(
    id="audio_to_video",
    label="Audio → Video",
    inputs=(
        Port("audio", "Audios", "audio"),
        Port("image", "Imagen de fondo", "image", many=False, required=False),
    ),
    output=Port("video", "Videos", "video"),
    # En slideshow la entrada de imágenes es obligatoria y acepta varias.
    port_rules=lambda params: {"image": {"many": True, "required": True}} if _a2v_slideshow(params) else {},
    primary="audio",
    plan_method="plan_audio_to_video",
    run_method="run_audio_to_video",
    build=_build_a2v,
    plan_items=_simple_items,
    output_attrs=lambda params: {},
    is_complete=_duration_matches,
    output_dir=lambda params: "videos",
)


_TRANSCRIBE_PARAMS = (
    "model_size", "device", "compute_type", "beam_size", "language", "vad_filter",
    "condition_on_previous_text", "word_timestamps", "initial_prompt", "output_format",
    "output_subfolder",
)


def _build_transcribe(inputs, params, ctx):
    opts = {k: params[k] for k in _TRANSCRIBE_PARAMS if k in params}
    return {"file_paths": _paths(inputs, "audio"), "base_folder": ctx.base_folder, **opts, "target": _target(ctx)}


def _transcribe_dir(params):
    language = params.get("language", whisper_options.DEFAULTS["language"])
    try:
        return "transcriptions/" + whisper_options.resolve_subfolder(params.get("output_subfolder"), language).casefold()
    except (ValueError, KeyError):
        return None


TRANSCRIBE = ToolDescriptor(
    id="transcribe",
    label="Transcribe",
    inputs=(Port("audio", "Audios", "audio"),),
    output=Port("subtitle", "Transcripciones", "subtitle"),
    primary="audio",
    plan_method="plan_transcribe",
    run_method="run_transcribe",
    build=_build_transcribe,
    plan_items=_simple_items,
    output_attrs=lambda params: {
        "lang": params.get("language", whisper_options.DEFAULTS["language"]),
        "format": params.get("output_format", whisper_options.DEFAULTS["output_format"]),
    },
    is_complete=_subtitle_complete,
    remote="whisper",
    output_dir=_transcribe_dir,
)


def _build_translate(inputs, params, ctx):
    language = params.get("source_language", "")
    prompt, glossary = ("", "")
    if ctx.host is not None and language:
        prompt, glossary = ctx.host.translation_assets(language)
    return {
        "file_paths": _paths(inputs, "subtitle"),
        "base_folder": ctx.base_folder,
        "output_subfolder": params.get("output_subfolder") or "english",
        "raw_title": ctx.run_params.get("raw_title", ""),
        "raw_publisher_info": ctx.run_params.get("raw_publisher_info", ""),
        "base_prompt": prompt,
        "glossary": glossary,
        "model": params.get("model", ""),
        "n_gpu_layers": params.get("n_gpu_layers", 20),
        "n_ctx": params.get("n_ctx", 4096),
        "temperature": params.get("temperature", 0.3),
        "source_language": language,
        "target": _target(ctx),
    }


def _translate_check(params):
    problems = []
    if not str(params.get("model", "")).strip():
        problems.append("Elige un modelo de traducción.")
    if not str(params.get("source_language", "")).strip():
        problems.append("Elige el idioma de origen (el de los prompts y el glosario).")
    return problems


def _translate_dir(params):
    sub = (params.get("output_subfolder") or "english").strip() or "english"
    return "transcriptions/" + sub.casefold()


TRANSLATE = ToolDescriptor(
    id="translate",
    label="Translate (.srt)",
    inputs=(Port("subtitle", "Subtítulos .srt", "subtitle", formats=("srt",)),),
    output=Port("subtitle", "Subtítulos traducidos", "subtitle"),
    primary="subtitle",
    plan_method="plan_translate",
    run_method="run_translate",
    build=_build_translate,
    plan_items=_simple_items,
    output_attrs=lambda params: {"lang": "en", "format": "srt"},
    is_complete=_subtitle_complete,
    remote="translation",
    output_dir=_translate_dir,
    run_params=("raw_title", "raw_publisher_info"),
    static_check=_translate_check,
)


def _build_embed(inputs, params, ctx):
    subs_by_key = {}
    for sub in inputs.get("subtitle", []):
        subs_by_key.setdefault(sub.key, sub.path)
    pairing = pair_keys([v.key for v in inputs.get("video", [])], subs_by_key)
    pairs = [
        {"video": v.path, "subtitle": subs_by_key[pairing[v.key]]}
        for v in inputs.get("video", [])
        if v.key in pairing
    ]
    # `output_subfolder` (de plantillas guardadas antes de que la tool escribiera en el propio
    # video) ya no existe: se ignora.
    return {
        "base_folder": ctx.base_folder,
        "pairs": pairs,
        "language": params.get("language", "eng"),
    }


EMBED_SUBTITLES = ToolDescriptor(
    id="embed_subtitles",
    label="Incrustar subtítulos",
    inputs=(
        Port("video", "Videos", "video"),
        Port("subtitle", "Subtítulos", "subtitle", formats=("srt", "vtt")),
    ),
    output=Port("video", "Videos con subtítulos", "video"),
    primary="video",
    plan_method="plan_embed_subtitles",
    run_method="run_embed_subtitles",
    build=_build_embed,
    plan_items=_simple_items,
    output_attrs=lambda params: {},
    # Escribe en los videos que recibe (no en una carpeta propia): sin output_dir.
    is_complete=_has_subtitles,
)


def _build_filenames(inputs, params, ctx):
    """
    `inputs["files"]`: las filas de core/pipeline/renames.translation_entries (no artefactos: el
    paso no tiene entradas conectadas, trabaja sobre los archivos de las fuentes).
    """
    language = params.get("source_language", "")
    prompt, glossary = ("", "")
    if ctx.host is not None and language:
        prompt, glossary = ctx.host.translation_assets(language, "filenames")
    return {
        "files": list(inputs.get("files", [])),
        "raw_publisher_info": ctx.run_params.get("raw_publisher_info", ""),
        "base_prompt": prompt,
        "glossary": glossary,
        "model": params.get("model", ""),
        "n_gpu_layers": params.get("n_gpu_layers", 20),
        "n_ctx": params.get("n_ctx", 4096),
        "temperature": params.get("temperature", 0.3),
        "target": _target(ctx),
    }


def _filenames_check(params):
    problems = _translate_check(params)
    if not isinstance(params.get("confirm", False), bool):
        problems.append("«Pedir confirmación» debe ser sí o no.")
    return problems


# Va primero y renombra EN SU LUGAR los archivos y carpetas de la carpeta base (ver core/pipeline/renames.py y
# runner._run_rename): no tiene entradas conectadas ni salida que otro paso pueda usar; los pasos
# siguientes ya reciben las fuentes con los nombres nuevos. El runner lo maneja aparte: su plan y su
# "salida completa" no tienen sentido (el nombre nuevo lo decide el modelo al ejecutar).
TRANSLATE_FILENAMES = ToolDescriptor(
    id="translate_filenames",
    label="Traducir nombres de archivo",
    inputs=(),
    output=Port("none", "Archivos de las fuentes, renombrados", "none"),
    primary="",
    plan_method="",
    run_method="run_translate_filenames_preview",
    build=_build_filenames,
    plan_items=lambda plan: [],
    output_attrs=lambda params: {},
    is_complete=lambda item, host: False,
    remote="translation",
    run_params=("raw_publisher_info",),
    static_check=_filenames_check,
)


TOOLS: dict[str, ToolDescriptor] = {
    t.id: t for t in (TRANSLATE_FILENAMES, OPTIMIZE_IMAGE, AUDIO_TO_VIDEO, TRANSCRIBE, TRANSLATE, EMBED_SUBTITLES)
}

FIRST_ONLY_TOOLS = {"translate_filenames"}  # solo pueden ir como primer paso

TOOL_PORTS = {t.id: tuple(p.name for p in t.inputs) for t in TOOLS.values()}
REMOTE_TOOLS = {t.id for t in TOOLS.values() if t.remote}


def _boundary_prefix(short: str, long: str) -> bool:
    """¿`short` es el comienzo de `long` y lo que sigue empieza con un separador? ("1" no es de "10_x")."""
    return len(short) < len(long) and long.startswith(short) and not long[len(short)].isalnum()


def pair_keys(primary, others) -> dict[str, str]:
    """
    {key principal: key de la otra entrada} para emparejar dos variantes de la misma pista.
    Primero las keys iguales; a las que quedan, la otra key que sea el comienzo de la suya (o al
    revés), con un separador justo después: "1_intro" ↔ "1_intro_cum sounds included". Si hay
    varias, gana la coincidencia más larga; si aun así empatan, o dos principales quieren la misma,
    esas quedan sin pareja (mejor avisar que emparejar mal).
    """
    others = list(dict.fromkeys(others))
    pairing = {k: k for k in primary if k in set(others)}
    free = [o for o in others if o not in pairing.values()]
    wanted: dict[str, str] = {}
    for key in dict.fromkeys(primary):
        if key in pairing:
            continue
        scored = [
            (min(len(o), len(key)), o) for o in free
            if _boundary_prefix(o, key) or _boundary_prefix(key, o)
        ]
        if not scored:
            continue
        best = max(n for n, _ in scored)
        top = [o for n, o in scored if n == best]
        if len(top) == 1:
            wanted[key] = top[0]
    claims: dict[str, int] = {}
    for other in wanted.values():
        claims[other] = claims.get(other, 0) + 1
    pairing.update({k: o for k, o in wanted.items() if claims[o] == 1})
    return pairing


def join_keys(descriptor: ToolDescriptor, inputs: dict[str, list[Artifact]]) -> tuple[set[str], set[str]]:
    """
    Para tools con dos entradas de lista que se emparejan por key (Incrustar subtítulos):
    (keys de la entrada principal que tienen pareja, keys de la principal que NO la tienen).
    Para el resto, todas las keys de la principal "tienen pareja".
    """
    primary = {a.key for a in inputs.get(descriptor.primary, [])}
    if descriptor.id != "embed_subtitles":
        return primary, set()
    matched = set(pair_keys(primary, [a.key for a in inputs.get("subtitle", [])]))
    return matched, primary - matched
