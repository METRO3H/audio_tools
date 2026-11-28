"""
core/actions/embed_subtitles.py
-------------------------------
Tool "Incrustar subtítulos": agrega a cada video su subtítulo como pista *soft* (se puede
activar/desactivar en el reproductor), sin recodificar audio ni video, EN EL PROPIO VIDEO: no se
crea una copia (sería duplicar gigas por cada video).

Cómo se reemplaza sin arriesgar el original: ffmpeg escribe <video>.part junto al video y, solo si
termina bien, el .part reemplaza al original (`os.replace`, atómico en el mismo disco). Si falla o se
cancela, el original queda intacto y el .part se borra.

El video conserva sus pistas de video y audio; las de subtítulos que ya tuviera se reemplazan por la
nueva (así, volver a incrustar tras retraducir no acumula pistas).

Contenedores: .mp4/.mov (pista mov_text), .mkv (srt) y .webm (webvtt). AVI no admite pistas de
subtítulos.

    pair_by_stem(videos, subtitles)   empareja por nombre (sin extensión, sin mayúsculas)
    resolve_embed_subtitles(opts, get_duration)  comprueba entradas y devuelve el plan
    EmbedSubtitlesAction.build_commands(plan)     un comando de ffmpeg por video
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from core import formats
from core.filenames import SAFE_PATH_LIMIT, utf16_len
from core.jobs import FfmpegCommand
from core.models import EmbedSubtitlesOptions

SUBTITLE_EXTS = {".srt", ".vtt"}
TEMP_SUFFIX = ".part"

# extensión del video -> (formato de ffmpeg, codec de la pista de subtítulos)
CONTAINERS: dict[str, tuple[str, str]] = {
    ".mp4": ("mp4", "mov_text"),
    ".mov": ("mov", "mov_text"),
    ".mkv": ("matroska", "srt"),
    ".webm": ("webm", "webvtt"),
}


def stem_key(path: Path | str) -> str:
    """Clave de emparejamiento: el nombre sin extensión, sin distinguir mayúsculas."""
    return Path(path).stem.casefold()


def temp_path(video: Path) -> Path:
    """Donde ffmpeg escribe antes de reemplazar al original: misma carpeta (mismo disco)."""
    return video.with_name(video.name + TEMP_SUFFIX)


@dataclass(frozen=True)
class Pairing:
    pairs: list[tuple[Path, Path]]   # (video, subtítulo), en el orden de los videos
    unmatched_videos: list[Path]
    unmatched_subtitles: list[Path]

    def to_dict(self) -> dict:
        return {
            "pairs": [{"video": str(v), "subtitle": str(s)} for v, s in self.pairs],
            "unmatched_videos": [str(v) for v in self.unmatched_videos],
            "unmatched_subtitles": [str(s) for s in self.unmatched_subtitles],
        }


def pair_by_stem(videos: list[Path], subtitles: list[Path]) -> Pairing:
    """
    Empareja cada video con el subtítulo del mismo nombre. Si hay dos subtítulos con el mismo
    nombre (a.srt y a.vtt), gana el .srt. Lo que no tiene pareja se devuelve aparte.
    """
    by_key: dict[str, Path] = {}
    for sub in sorted(subtitles, key=lambda p: (p.suffix.lower() != ".srt", p.name)):
        by_key.setdefault(stem_key(sub), sub)

    pairs: list[tuple[Path, Path]] = []
    unmatched_videos: list[Path] = []
    used: set[Path] = set()
    for video in videos:
        sub = by_key.get(stem_key(video))
        if sub is None:
            unmatched_videos.append(video)
        else:
            pairs.append((video, sub))
            used.add(sub)
    unmatched_subs = [s for s in subtitles if s not in used]
    return Pairing(pairs, unmatched_videos, unmatched_subs)


@dataclass(frozen=True)
class EmbedSubtitlesItem:
    index: int
    video: Path
    subtitle: Path
    duration: float

    @property
    def name(self) -> str:
        return self.video.name

    @property
    def output(self) -> Path:
        """El video se modifica en su sitio: la salida ES el video."""
        return self.video

    @property
    def temp(self) -> Path:
        return temp_path(self.video)


@dataclass(frozen=True)
class EmbedSubtitlesPlan:
    language: str
    files: list[EmbedSubtitlesItem]

    @property
    def output_dir(self) -> Path | None:
        """La carpeta del primer video (la que se ofrece abrir al terminar)."""
        return self.files[0].video.parent if self.files else None

    def to_dict(self) -> dict:
        return {
            "output_dir": str(self.output_dir) if self.output_dir else "",
            "language": self.language,
            "files": [
                {
                    "index": f.index,
                    "name": f.name,
                    "path": str(f.video),
                    "subtitle": str(f.subtitle),
                    "subtitle_name": f.subtitle.name,
                    "duration": f.duration,
                    "output": str(f.output),
                    "output_name": f.output.name,
                }
                for f in self.files
            ],
            "total_duration": sum(f.duration for f in self.files),
        }


def resolve_embed_subtitles(
    opts: EmbedSubtitlesOptions, get_duration: Callable[[Path], float]
) -> EmbedSubtitlesPlan:
    """
    Plan sin efectos. Es un error: que no exista la carpeta base, un video o un subtítulo; que el
    formato no sea compatible (o el contenedor no admita subtítulos); que el mismo video aparezca dos
    veces; o que la ruta del temporal supere el límite seguro de Windows.
    """
    base = Path(opts.base_folder)
    if not base.is_dir():
        raise ValueError(f"La carpeta base no existe: {base}")

    video_exts = formats.extensions("video")
    known = opts.durations or [None] * len(opts.pairs)

    items: list[EmbedSubtitlesItem] = []
    seen: set[str] = set()
    for i, (pair, duration) in enumerate(zip(opts.pairs, known)):
        video, subtitle = Path(pair["video"]), Path(pair["subtitle"])
        ext = video.suffix.lower()
        if ext not in video_exts:
            raise ValueError(f"«{video.name}» no es un video compatible.")
        if ext not in CONTAINERS:
            raise ValueError(
                f"«{video.name}»: el formato {ext} no admite pistas de subtítulos. "
                "Conviértelo a .mp4 o .mkv."
            )
        if subtitle.suffix.lower() not in SUBTITLE_EXTS:
            raise ValueError(f"«{subtitle.name}» no es un subtítulo compatible (.srt o .vtt).")
        for path in (video, subtitle):
            if not path.is_file():
                raise ValueError(f"No se encontró el archivo «{path.name}».")

        identity = str(video.resolve()).casefold()
        if identity in seen:
            raise ValueError(f"«{video.name}» está dos veces: quita uno de los dos.")
        seen.add(identity)
        if utf16_len(str(temp_path(video))) > SAFE_PATH_LIMIT:
            raise ValueError(
                f"La ruta de «{video.name}» es demasiado larga para Windows "
                f"(más de {SAFE_PATH_LIMIT - len(TEMP_SUFFIX)} caracteres). Usa una carpeta más corta."
            )

        if duration is not None and duration > 0:
            seconds = float(duration)
        else:
            try:
                seconds = float(get_duration(video))
            except ValueError as exc:
                raise ValueError(
                    f"No se pudo leer la duración de «{video.name}». "
                    "¿El archivo está dañado o su formato no es compatible?"
                ) from exc

        items.append(EmbedSubtitlesItem(i, video, subtitle, seconds))

    return EmbedSubtitlesPlan(opts.language, items)


def replace_original(item: EmbedSubtitlesItem) -> None:
    """El temporal que escribió ffmpeg pasa a ser el video."""
    try:
        os.replace(item.temp, item.video)
    except OSError as exc:
        raise ValueError(
            f"No se pudo reemplazar «{item.name}» (¿está abierto en un reproductor?): {exc}"
        ) from exc


def remove_temps(plan: EmbedSubtitlesPlan) -> None:
    """Borra los temporales que hayan quedado (un comando que falló o se canceló)."""
    for item in plan.files:
        try:
            item.temp.unlink(missing_ok=True)
        except OSError:
            pass


class EmbedSubtitlesAction:
    def build_commands(self, plan: EmbedSubtitlesPlan) -> list[FfmpegCommand]:
        """Un comando por video; al terminar bien, el temporal reemplaza al original."""
        return [
            FfmpegCommand(
                args=self.build_args(item, plan.language),
                duration=item.duration,
                output=item.output,
                label=item.name,
                finalize=lambda item=item: replace_original(item),
            )
            for item in plan.files
        ]

    @staticmethod
    def build_args(item: EmbedSubtitlesItem, language: str) -> list[str]:
        # Solo video y audio del original (`?`: un video sin audio no falla) y la pista nueva: las
        # pistas de subtítulos anteriores no se copian. Copiar sin recodificar: es casi instantáneo.
        # `-f`: el temporal termina en .part y ffmpeg no puede deducir el formato de la extensión.
        muxer, codec = CONTAINERS[item.video.suffix.lower()]
        return [
            "-y",
            "-i", str(item.video),
            "-i", str(item.subtitle),
            "-map", "0:v",
            "-map", "0:a?",
            "-map", "1:0",
            "-c:v", "copy",
            "-c:a", "copy",
            "-c:s", codec,
            "-metadata:s:s:0", f"language={language}",
            "-disposition:s:0", "default",
            "-f", muxer,
            str(item.temp),
        ]
