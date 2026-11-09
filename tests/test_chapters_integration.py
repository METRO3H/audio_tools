"""
Translate Chapters con ffmpeg/ffprobe REALES: ChaptersAction.apply sobre un archivo que ya tiene
capítulos y tags. Regresión de un bug real: con `-map_metadata 1`, ffmpeg conservaba los capítulos
originales (los títulos traducidos no se escribían) y borraba artist/title, aunque apply informaba
éxito. Si no hay ffmpeg/ffprobe, se saltea.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import config
from core.chapters_metadata import write_ffmetadata
from core.media_info import get_chapters
from core.process import NO_WINDOW
from core.translation.chapters_action import ChaptersAction


def _find(configured, name):
    if Path(configured).exists():
        return Path(configured)
    found = shutil.which(name)
    return Path(found) if found else None


FFMPEG = _find(config.FFMPEG_BIN, "ffmpeg")
FFPROBE = _find(config.FFPROBE_BIN, "ffprobe")
pytestmark = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg/ffprobe no disponibles")

ORIGINAL = [
    {"title": "Orig1", "start": 0.0, "end": 2.0},
    {"title": "Orig2", "start": 2.0, "end": 4.0},
]
CODECS = {".mp3": ["-c:a", "libmp3lame"], ".m4a": ["-c:a", "aac"], ".mkv": ["-c:a", "aac"]}


def make_media(tmp_path: Path, ext: str) -> Path:
    meta = tmp_path / "orig_meta.txt"
    write_ffmetadata(meta, ORIGINAL)
    out = tmp_path / f"src{ext}"
    result = subprocess.run(
        [str(FFMPEG), "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-i", str(meta),
         "-map", "0", "-map_chapters", "1", "-metadata", "artist=ArtistX", "-metadata", "title=TitleX",
         *CODECS[ext], str(out)],
        capture_output=True, creationflags=NO_WINDOW,
    )
    if result.returncode != 0:
        pytest.skip(f"este ffmpeg no puede generar {ext}")
    return out


def global_tags(path: Path) -> dict:
    result = subprocess.run(
        [str(FFPROBE), "-v", "error", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", creationflags=NO_WINDOW,
    )
    tags = json.loads(result.stdout)["format"].get("tags", {})
    return {k.lower(): v for k, v in tags.items() if k.lower() in ("artist", "title")}


@pytest.mark.parametrize("ext", [".mp3", ".m4a", ".mkv"])
def test_apply_writes_the_translated_titles_and_keeps_tags_and_unchecked_chapters(tmp_path, ext):
    media = make_media(tmp_path, ext)
    read = lambda p: get_chapters(FFPROBE, p)  # noqa: E731
    before = read(media)
    assert [c["title"] for c in before] == ["Orig1", "Orig2"]

    # Como lo manda el frontend: solo el capítulo marcado, con los tiempos de la vista previa.
    result = ChaptersAction().apply(FFMPEG, [
        {"path": str(media), "chapters": [{"title": "Trad1", "start": before[0]["start"], "end": before[0]["end"]}]},
    ], get_chapters=read)

    assert result == {"applied": [str(media)], "errors": []}
    assert [c["title"] for c in read(media)] == ["Trad1", "Orig2"]
    assert global_tags(media) == {"artist": "ArtistX", "title": "TitleX"}


def test_titles_with_ffmetadata_special_characters_survive_the_round_trip(tmp_path):
    media = make_media(tmp_path, ".mp3")
    read = lambda p: get_chapters(FFPROBE, p)  # noqa: E731
    before = read(media)
    titles = ["C:\\ruta\\uno = 1", "dos; #tres"]
    ChaptersAction().apply(FFMPEG, [
        {"path": str(media), "chapters": [
            {"title": t, "start": c["start"], "end": c["end"]} for t, c in zip(titles, before)
        ]},
    ], get_chapters=read)
    assert [c["title"] for c in read(media)] == titles


def stream_types(path: Path) -> list[str]:
    result = subprocess.run(
        [str(FFPROBE), "-v", "error", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", creationflags=NO_WINDOW,
    )
    return [s["codec_type"] for s in json.loads(result.stdout)["streams"]]


@pytest.mark.parametrize("ext, sub_codec", [(".mkv", "srt"), (".mp4", "mov_text")])
def test_apply_keeps_every_audio_and_subtitle_track(tmp_path, ext, sub_codec):
    # Sin `-map 0`, ffmpeg se quedaba con UNA pista por tipo: el archivo (reescrito en su sitio)
    # perdía para siempre el segundo audio y, en mp4, también los subtítulos.
    srt = tmp_path / "sub.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHola\n", encoding="utf-8")
    meta = tmp_path / "meta.txt"
    write_ffmetadata(meta, ORIGINAL)
    media = tmp_path / f"multi{ext}"
    made = subprocess.run(
        [str(FFMPEG), "-y", "-f", "lavfi", "-i", "testsrc=duration=4:size=64x64",
         "-f", "lavfi", "-i", "sine=duration=4", "-f", "lavfi", "-i", "sine=frequency=880:duration=4",
         "-i", str(srt), "-i", str(meta), "-map", "0", "-map", "1", "-map", "2", "-map", "3",
         "-map_chapters", "4", "-c:v", "libx264", "-c:a", "aac", "-c:s", sub_codec, str(media)],
        capture_output=True, creationflags=NO_WINDOW,
    )
    if made.returncode != 0:
        pytest.skip(f"este ffmpeg no puede generar el {ext} de prueba")
    read = lambda p: get_chapters(FFPROBE, p)  # noqa: E731
    before_streams = [t for t in stream_types(media) if t != "data"]  # mp4: los capítulos son una pista "data"
    before = read(media)

    result = ChaptersAction().apply(FFMPEG, [
        {"path": str(media), "chapters": [{"title": "Trad1", "start": before[0]["start"], "end": before[0]["end"]}]},
    ], get_chapters=read)

    assert result["errors"] == []
    assert [t for t in stream_types(media) if t != "data"] == before_streams == ["video", "audio", "audio", "subtitle"]
    assert [c["title"] for c in read(media)] == ["Trad1", "Orig2"]
