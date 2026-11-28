"""
core/actions/embed_subtitles.py
-------------------------------
Tool "Incrustar subtítulos": agrega a cada video su subtítulo como pista *soft* (se puede
activar/desactivar en el reproductor), sin recodificar audio ni video. La salida es siempre un
.mp4 con la pista en mov_text, en <base>/videos/<subcarpeta>/<nombre del video>.mp4; el video
original no se toca.

    pair_by_stem(videos, subtitles)   empareja por nombre (sin extensión, sin mayúsculas)
    resolve_embed_subtitles(opts, get_duration)  comprueba entradas y devuelve el plan
    EmbedSubtitlesAction.build_commands(plan)     un comando de ffmpeg por video
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from core import formats
from core.filenames import SAFE_PATH_LIMIT, utf16_len
from core.jobs import FfmpegCommand
from core.models import EmbedSubtitlesOptions

VIDEOS_SUBFOLDER = "videos"
OUTPUT_EXTENSION = ".mp4"
SUBTITLE_EXTS = {".srt", ".vtt"}


def stem_key(path: Path | str) -> str:
    """Clave de emparejamiento: el nombre sin extensión, sin distinguir mayúsculas."""
    return Path(path).stem.casefold()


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
    output: Path
    exists: bool

    @property
    def name(self) -> str:
        return self.video.name


@dataclass(frozen=True)
class EmbedSubtitlesPlan:
    output_dir: Path
    language: str
    files: list[EmbedSubtitlesItem]

    def to_dict(self) -> dict:
        return {
            "output_dir": str(self.output_dir),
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
                    "exists": f.exists,
                }
                for f in self.files
            ],
            "total_duration": sum(f.duration for f in self.files),
        }


def _same_file(a: Path, b: Path) -> bool:
    return str(a.resolve()).casefold() == str(b.resolve()).casefold()


def resolve_embed_subtitles(
    opts: EmbedSubtitlesOptions, get_duration: Callable[[Path], float]
) -> EmbedSubtitlesPlan:
    """
    Plan sin efectos. Es un error: que no exista la carpeta base, un video o un subtítulo; que el
    formato no sea compatible; que dos videos den la misma salida; que la salida sea el propio
    video de entrada; o que la ruta supere el límite seguro de Windows.
    """
    base = Path(opts.base_folder)
    if not base.is_dir():
        raise ValueError(f"La carpeta base no existe: {base}")

    video_exts = formats.extensions("video")
    output_dir = base / VIDEOS_SUBFOLDER / opts.output_subfolder
    known = opts.durations or [None] * len(opts.pairs)

    items: list[EmbedSubtitlesItem] = []
    seen: dict[str, Path] = {}
    for i, (pair, duration) in enumerate(zip(opts.pairs, known)):
        video, subtitle = Path(pair["video"]), Path(pair["subtitle"])
        if video.suffix.lower() not in video_exts:
            raise ValueError(f"«{video.name}» no es un video compatible.")
        if subtitle.suffix.lower() not in SUBTITLE_EXTS:
            raise ValueError(f"«{subtitle.name}» no es un subtítulo compatible (.srt o .vtt).")
        for path in (video, subtitle):
            if not path.is_file():
                raise ValueError(f"No se encontró el archivo «{path.name}».")

        output = output_dir / f"{video.stem}{OUTPUT_EXTENSION}"
        if _same_file(output, video):
            raise ValueError(
                f"«{video.name}» ya está en la carpeta de salida (videos/{opts.output_subfolder}): "
                "se sobrescribiría. Elige otra subcarpeta de salida."
            )
        earlier = seen.get(output.name.casefold())
        if earlier is not None:
            raise ValueError(
                f"«{earlier.name}» y «{video.name}» darían el mismo video («{output.name}»). "
                "Quita uno de los dos."
            )
        seen[output.name.casefold()] = video
        if utf16_len(str(output)) > SAFE_PATH_LIMIT:
            raise ValueError(
                f"La ruta de «{output.name}» es demasiado larga para Windows "
                f"(más de {SAFE_PATH_LIMIT} caracteres). Usa una carpeta base más corta."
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

        items.append(EmbedSubtitlesItem(i, video, subtitle, seconds, output, output.exists()))

    return EmbedSubtitlesPlan(output_dir, opts.language, items)


class EmbedSubtitlesAction:
    def build_commands(self, plan: EmbedSubtitlesPlan) -> list[FfmpegCommand]:
        """Un comando por video. No toca el disco: quien ejecuta crea la carpeta de salida."""
        return [
            FfmpegCommand(
                args=self.build_args(item, plan.language),
                duration=item.duration,
                output=item.output,
                label=item.name,
            )
            for item in plan.files
        ]

    @staticmethod
    def build_args(item: EmbedSubtitlesItem, language: str) -> list[str]:
        # Solo video y audio del original (`?`: un video sin audio no falla) y la pista nueva.
        # Copiar sin recodificar: es casi instantáneo. mov_text es el formato de texto de mp4.
        return [
            "-y",
            "-i", str(item.video),
            "-i", str(item.subtitle),
            "-map", "0:v",
            "-map", "0:a?",
            "-map", "1:0",
            "-c:v", "copy",
            "-c:a", "copy",
            "-c:s", "mov_text",
            "-metadata:s:s:0", f"language={language}",
            "-disposition:s:0", "default",
            str(item.output),
        ]
