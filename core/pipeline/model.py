"""
core/pipeline/model.py
----------------------
La plantilla de un pipeline y su validación de FORMA (sin disco, sin saber qué hace cada tool más
allá de su lista de puertos). La validación de contenido (tipos, parámetros, choques de salida)
vive en validate.py.

Forma (JSON, claves snake_case):
    {
      "schema_version": 1,
      "id": "asmr", "name": "ASMR",
      "sources": [
        {"id": "voz", "label": "Audios voz", "kind": "audio", "rule": "voice"},
        {"id": "otra", "label": "...", "kind": "subtitle", "rule": "folder", "folder": "transcriptions/japanese"}
      ],
      "steps": [
        {"id": "s1", "tool": "transcribe", "label": "", "target": "local", "on_existing": "skip",
         "inputs": {"audio": "source:voz"}, "params": {...}, "ui": {...}}
      ]
    }

Los pasos se ejecutan en el orden de la lista y cada entrada solo puede venir de una fuente o de un
paso ANTERIOR: así no hay ciclos posibles y el orden que ve el usuario es el de ejecución.
`ui` es opaco para el backend (lo usa el editor para volver a mostrar sus formularios).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

SCHEMA_VERSION = 1

KINDS = ("audio", "video", "image", "subtitle")

# Reglas de cada tipo de fuente (ver sources.py para qué archivos toma cada una).
SOURCE_RULES = {
    "audio": ("voice", "final", "all", "folder"),
    "video": ("videos", "folder"),
    "image": ("images", "all", "folder"),
    "subtitle": ("folder",),
}

TARGETS = ("local", "remote")
ON_EXISTING = ("skip", "overwrite")

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_MAX_NAME = 80
_MAX_UI_BYTES = 32 * 1024
_DRIVE = re.compile(r"^[A-Za-z]:")


@dataclass(frozen=True)
class Source:
    id: str
    label: str
    kind: str
    rule: str
    folder: str = ""

    def to_dict(self) -> dict:
        out = {"id": self.id, "label": self.label, "kind": self.kind, "rule": self.rule}
        if self.rule == "folder":
            out["folder"] = self.folder
        return out


@dataclass(frozen=True)
class Step:
    id: str
    tool: str
    label: str
    inputs: dict[str, str]     # puerto -> "source:<id>" | "step:<id>"
    params: dict
    target: str = "local"
    on_existing: str = "skip"
    ui: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "tool": self.tool, "label": self.label, "target": self.target,
            "on_existing": self.on_existing, "inputs": dict(self.inputs),
            "params": dict(self.params), "ui": dict(self.ui),
        }


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    sources: tuple[Source, ...]
    steps: tuple[Step, ...]

    def to_dict(self) -> dict:
        return {
            "schema_version": SCHEMA_VERSION,
            "id": self.id,
            "name": self.name,
            "sources": [s.to_dict() for s in self.sources],
            "steps": [s.to_dict() for s in self.steps],
        }

    def source(self, source_id: str) -> Source | None:
        return next((s for s in self.sources if s.id == source_id), None)

    def step(self, step_id: str) -> Step | None:
        return next((s for s in self.steps if s.id == step_id), None)


def parse_ref(ref: str) -> tuple[str, str]:
    """'source:voz' -> ('source', 'voz'); 'step:s1' -> ('step', 's1'). ValueError si no vale."""
    if isinstance(ref, str) and ":" in ref:
        kind, _, ident = ref.partition(":")
        if kind in ("source", "step") and _ID_RE.match(ident):
            return kind, ident
    raise ValueError(f"La conexión «{ref}» no es válida.")


def safe_relative_folder(raw: str) -> str:
    """Una carpeta relativa a la carpeta base, sin salir de ella ('audios/raw')."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("La carpeta de la fuente no puede estar vacía.")
    text = raw.strip().replace("\\", "/").strip("/")
    parts = text.split("/")
    if _DRIVE.match(text) or raw.strip().startswith(("/", "\\")) or any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"La carpeta «{raw}» debe ser relativa a la carpeta base, sin «..».")
    return "/".join(parts)


def _text(raw: dict, key: str, where: str, required: bool = True, max_len: int = _MAX_NAME) -> str:
    value = raw.get(key, "")
    if not isinstance(value, str):
        raise ValueError(f"{where}: «{key}» debe ser un texto.")
    value = value.strip()
    if required and not value:
        raise ValueError(f"{where}: falta «{key}».")
    if len(value) > max_len:
        raise ValueError(f"{where}: «{key}» es demasiado largo (máximo {max_len}).")
    return value


def _ident(raw: dict, where: str) -> str:
    value = raw.get("id")
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise ValueError(f"{where}: el id «{value}» no es válido (minúsculas, números, - o _).")
    return value


def _check_keys(raw, allowed: set[str], where: str) -> None:
    if not isinstance(raw, dict):
        raise ValueError(f"{where} debe ser un objeto.")
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ValueError(f"{where}: claves desconocidas: " + ", ".join(unknown))


def parse_template(raw, tool_ports: dict[str, tuple[str, ...]], remote_tools: set[str]) -> Template:
    """
    Valida la forma de una plantilla. `tool_ports`: {tool_id: (puertos de entrada)} del registro;
    `remote_tools`: las tools que pueden correr en el mediador. Levanta ValueError con un mensaje
    legible.
    """
    _check_keys(raw, {"schema_version", "id", "name", "sources", "steps"}, "La plantilla")
    version = raw.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ValueError(f"Versión de plantilla no soportada: {version!r} (se espera {SCHEMA_VERSION}).")

    tpl_id = _ident(raw, "La plantilla")
    name = _text(raw, "name", "La plantilla")

    raw_sources = raw.get("sources", [])
    raw_steps = raw.get("steps", [])
    if not isinstance(raw_sources, list) or not isinstance(raw_steps, list):
        raise ValueError("«sources» y «steps» deben ser listas.")
    if not raw_steps:
        raise ValueError("El pipeline no tiene pasos.")

    seen: set[str] = set()

    def claim(ident: str, where: str) -> None:
        if ident in seen:
            raise ValueError(f"{where}: el id «{ident}» está repetido.")
        seen.add(ident)

    sources: list[Source] = []
    for i, s in enumerate(raw_sources, 1):
        where = f"Fuente {i}"
        _check_keys(s, {"id", "label", "kind", "rule", "folder"}, where)
        sid = _ident(s, where)
        claim(sid, where)
        label = _text(s, "label", where, required=False) or sid
        kind = s.get("kind")
        if kind not in KINDS:
            raise ValueError(f"{where}: el tipo «{kind}» no existe.")
        rule = s.get("rule")
        if rule not in SOURCE_RULES[kind]:
            raise ValueError(f"{where}: la regla «{rule}» no vale para el tipo «{kind}».")
        try:
            folder = safe_relative_folder(s.get("folder", "")) if rule == "folder" else ""
        except ValueError as exc:
            # Que se sepa CUÁL fuente: con varias, "la carpeta no puede estar vacía" no alcanza.
            raise ValueError(f"{where} («{label}»): {exc}") from None
        sources.append(Source(sid, label, kind, rule, folder))

    source_ids = {s.id for s in sources}
    steps: list[Step] = []
    for i, st in enumerate(raw_steps, 1):
        where = f"Paso {i}"
        _check_keys(st, {"id", "tool", "label", "target", "on_existing", "inputs", "params", "ui"}, where)
        step_id = _ident(st, where)
        claim(step_id, where)
        tool = st.get("tool")
        if tool not in tool_ports:
            raise ValueError(f"{where}: la tool «{tool}» no existe.")
        label = _text(st, "label", where, required=False)
        target = st.get("target", "local")
        if target not in TARGETS:
            raise ValueError(f"{where}: «target» debe ser «local» o «remote».")
        if target == "remote" and tool not in remote_tools:
            raise ValueError(f"{where}: esta tool no se puede ejecutar en el mediador.")
        on_existing = st.get("on_existing", "skip")
        if on_existing not in ON_EXISTING:
            raise ValueError(f"{where}: «on_existing» debe ser «skip» u «overwrite».")

        inputs = st.get("inputs", {})
        if not isinstance(inputs, dict):
            raise ValueError(f"{where}: «inputs» debe ser un objeto.")
        earlier_steps = {s.id for s in steps}
        clean_inputs: dict[str, str] = {}
        for port, ref in inputs.items():
            if port not in tool_ports[tool]:
                raise ValueError(f"{where}: la entrada «{port}» no existe en esta tool.")
            kind, ident = parse_ref(ref)
            if kind == "source" and ident not in source_ids:
                raise ValueError(f"{where}: la fuente «{ident}» no existe.")
            if kind == "step" and ident not in earlier_steps:
                if ident == step_id or any(x.get("id") == ident for x in raw_steps if isinstance(x, dict)):
                    raise ValueError(
                        f"{where}: la entrada «{port}» depende de un paso que no va antes. "
                        "Cada paso solo puede usar fuentes o pasos anteriores."
                    )
                raise ValueError(f"{where}: el paso «{ident}» no existe.")
            clean_inputs[port] = f"{kind}:{ident}"

        params = st.get("params", {})
        ui = st.get("ui", {})
        if not isinstance(params, dict) or not isinstance(ui, dict):
            raise ValueError(f"{where}: «params» y «ui» deben ser objetos.")
        if len(json.dumps(ui)) > _MAX_UI_BYTES:
            raise ValueError(f"{where}: «ui» es demasiado grande.")
        steps.append(Step(step_id, tool, label, clean_inputs, dict(params), target, on_existing, dict(ui)))

    return Template(tpl_id, name, tuple(sources), tuple(steps))
