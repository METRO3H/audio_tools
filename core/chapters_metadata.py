"""
core/chapters_metadata.py
-------------------------
Capítulos de un archivo multimedia: escritura del archivo de metadatos
(formato FFMETADATA1 de ffmpeg) e incrustación en un archivo ya generado.

Lo usa Merge (para incrustar capítulos sin traducir) y Translate Chapters, vía
core/translation/chapters_action.py::ChaptersAction.apply (para escribir los títulos ya
traducidos, sobre el mismo archivo).
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Iterable

from core.process import NO_WINDOW


def write_ffmetadata(path: Path, chapters: Iterable[dict]) -> None:
    """
    Escribe `path` con un bloque [CHAPTER] por capítulo.

    chapters: [{"title": str, "start": segundos, "end": segundos}, ...]
    El título se aplana a una sola línea (un salto de línea rompería el formato) y se escapan
    los caracteres especiales de FFMETADATA1 (sin escapar, ffmpeg se comía las barras invertidas).
    """
    lines = [";FFMETADATA1", ""]
    for chapter in chapters:
        title = _escape(" ".join(str(chapter["title"]).split()))
        lines += [
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={round(chapter['start'] * 1000)}",
            f"END={round(chapter['end'] * 1000)}",
            f"title={title}",
            "",
        ]
    path.write_text("\n".join(lines), encoding="utf-8")


_SPECIAL = ("\\", "=", ";", "#")  # la barra invertida primero, para no escapar los escapes nuevos


def _escape(value: str) -> str:
    for ch in _SPECIAL:
        value = value.replace(ch, "\\" + ch)
    return value


def embed_chapters(
    ffmpeg_bin: Path | str,
    media_file: Path,
    chapters: Iterable[dict],
    workdir: Path,
) -> str | None:
    """
    Incrusta `chapters` en `media_file` (sin recodificar: -c copy, tarda menos de un segundo).
    Reemplaza TODOS los capítulos que tuviera por `chapters`, y conserva sus tags globales.

    Devuelve None si salió bien, o un mensaje con el motivo si ffmpeg falló.
    En ese caso `media_file` queda intacto. Si no se puede ejecutar ffmpeg, la
    excepción se propaga.
    """
    metadata = workdir / "chapters_metadata.txt"
    write_ffmetadata(metadata, chapters)

    temp = media_file.with_suffix(".chapters_tmp" + media_file.suffix)
    try:
        result = subprocess.run(
            [
                str(ffmpeg_bin), "-y",
                "-i", str(media_file),
                "-i", str(metadata),
                # TODAS las pistas del archivo: sin esto ffmpeg elige una por tipo y, como el
                # resultado reemplaza al original, se perdían audios y subtítulos extra. Menos las
                # de datos: en mp4/m4a los capítulos viejos son una pista de datos, que no se puede
                # copiar ("Conversion failed!") y que igual reemplazan los nuevos.
                "-map", "0",
                "-map", "-0:d?",
                # Tags globales (artist, title…) del propio archivo y capítulos del ffmetadata.
                # Con solo `-map_metadata 1`, ffmpeg copia los capítulos que el archivo ya tenía
                # (los nuevos no se escriben) y descarta sus tags.
                "-map_metadata", "0",
                "-map_chapters", "1",
                "-c", "copy",
                str(temp),
            ],
            capture_output=True,
            creationflags=NO_WINDOW,
        )
        if result.returncode == 0 and temp.exists():
            temp.replace(media_file)
            return None
        return _last_line(result.stderr) or f"ffmpeg terminó con código {result.returncode}"
    finally:
        if temp.exists():
            temp.unlink()


def _last_line(stderr: bytes | None) -> str:
    lines = [ln.strip() for ln in (stderr or b"").decode("utf-8", errors="replace").splitlines() if ln.strip()]
    return lines[-1] if lines else ""
