"""
core/pipeline/sources.py
------------------------
Qué archivos toma cada fuente de la carpeta base. Solo lee el disco; no escribe nada.

Reglas (ver model.SOURCE_RULES):
    audio · voice   audios/noSe si existe y tiene audios; si no, audios
    audio · final   audios/se si existe y tiene audios; si no, audios
    audio · all     audios
    video · videos  videos
    image · images  la imagen más liviana de images/ (sin las '_opt'): una sola, la de fondo
    image · all     todas las imágenes de images/ (sin las '_opt'): p. ej. para el slideshow
    * · folder      todos los archivos del tipo en <carpeta> (relativa a la base)

Nada es recursivo. Los nombres de carpeta no distinguen mayúsculas (Windows).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from core import formats
from core.pipeline.model import Source
from core.pipeline.registry import Artifact, file_key
from util.image_optimizer import OPT_SUFFIX, SUPPORTED_EXTS as IMAGE_EXTS

SUBTITLE_EXTS = {".srt", ".vtt"}


def _exts(kind: str) -> set[str]:
    if kind == "audio":
        return formats.extensions("audio")
    if kind == "video":
        return formats.extensions("video")
    if kind == "image":
        return set(IMAGE_EXTS)
    return set(SUBTITLE_EXTS)


def _files(folder: Path, kind: str) -> list[Path]:
    if not folder.is_dir():
        return []
    exts = _exts(kind)
    found = [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in exts]
    if kind == "image":
        found = [f for f in found if not f.stem.endswith(OPT_SUFFIX)]
    return sorted(found, key=lambda f: f.name.casefold())


@dataclass(frozen=True)
class ResolvedSource:
    source: Source
    folder: str                 # carpeta relativa que se usó ("audios/noSe")
    artifacts: list[Artifact]
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.source.id,
            "folder": self.folder,
            "files": [a.path for a in self.artifacts],
            "error": self.error,
        }


def _artifact(path: Path, kind: str) -> Artifact:
    attrs = {"format": path.suffix.lower().lstrip(".")} if kind == "subtitle" else {}
    return Artifact(str(path), kind, file_key(path), attrs)


def resolve_source(source: Source, base_folder: str | Path) -> ResolvedSource:
    base = Path(base_folder)
    kind = source.kind

    if source.rule in ("voice", "final"):
        preferred = "audios/noSe" if source.rule == "voice" else "audios/se"
        files = _files(base / preferred, kind)
        folder = preferred if files else "audios"
        if not files:
            files = _files(base / "audios", kind)
    elif source.rule == "all":
        folder = "audios" if kind == "audio" else "images"
        files = _files(base / folder, kind)
    elif source.rule == "videos":
        folder = "videos"
        files = _files(base / folder, kind)
    elif source.rule == "images":
        folder = "images"
        images = _files(base / folder, kind)
        files = [min(images, key=lambda f: (f.stat().st_size, f.name))] if images else []
    else:  # folder
        folder = source.folder
        files = _files(base / folder, kind)

    error = None if files else f"No hay archivos en ./{folder}"
    return ResolvedSource(source, folder, [_artifact(f, kind) for f in files], error)


def apply_override(resolved: ResolvedSource, paths: list[str] | None) -> ResolvedSource:
    """
    La selección manual de la vista previa: un subconjunto de lo que encontró la regla (en el
    orden de la regla). Una ruta que la regla no encontró es un error: evita meter archivos de
    otro tipo o de otra carpeta por la puerta de atrás.
    """
    if paths is None:
        return resolved
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        raise ValueError(f"La selección de la fuente «{resolved.source.label}» no es válida.")
    wanted = {p.casefold() for p in paths}
    known = {a.path.casefold() for a in resolved.artifacts}
    extra = sorted(p for p in paths if p.casefold() not in known)
    if extra:
        raise ValueError(
            f"«{Path(extra[0]).name}» no pertenece a la fuente «{resolved.source.label}»."
        )
    chosen = [a for a in resolved.artifacts if a.path.casefold() in wanted]
    error = None if chosen else f"No se eligió ningún archivo de «{resolved.source.label}»"
    return ResolvedSource(resolved.source, resolved.folder, chosen, error)
