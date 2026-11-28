"""Incrustar subtítulos: opciones, emparejamiento, plan, comandos, API y una prueba con ffmpeg real."""
import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

import config
from core.actions.embed_subtitles import (
    EmbedSubtitlesAction,
    pair_by_stem,
    remove_temps,
    resolve_embed_subtitles,
)
from core.ffmpeg_runner import FFmpegRunner
from core.filenames import SAFE_PATH_LIMIT
from core.jobs import JobEvents, run_ffmpeg_commands
from core.models import EmbedSubtitlesOptions
from core.process import NO_WINDOW

SRT = "1\n00:00:00,000 --> 00:00:01,000\nHello\n"


def touch(path: Path, content: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def setup(tmp_path, *stems):
    pairs = []
    for stem in stems:
        v = touch(tmp_path / "videos" / f"{stem}.mp4")
        s = touch(tmp_path / "transcriptions" / "english" / f"{stem}.srt", SRT)
        pairs.append({"video": str(v), "subtitle": str(s)})
    return pairs


def options(tmp_path, pairs, **extra):
    return EmbedSubtitlesOptions.from_dict({"base_folder": str(tmp_path), "pairs": pairs, **extra})


def no_probe(path):
    raise AssertionError("no debía llamarse a ffprobe")


# ── Opciones ─────────────────────────────────────────────────────────────────


def test_defaults(tmp_path):
    o = options(tmp_path, [{"video": "a.mp4", "subtitle": "a.srt"}], job_id="j")
    assert (o.language, o.durations, o.job_id) == ("eng", None, "j")


@pytest.mark.parametrize(
    "extra, message",
    [
        ({"pairs": []}, "al menos un video"),
        ({"pairs": [{"video": "a.mp4"}]}, "lista de {video, subtitle}"),
        ({"pairs": [{"video": "a.mp4", "subtitle": ""}]}, "lista de {video, subtitle}"),
        ({"pairs": [{"video": "a.mp4", "subtitle": "a.srt", "x": 1}]}, "lista de {video, subtitle}"),
        ({"language": "en"}, "language"),
        ({"durations": [1, 2]}, "durations"),
        ({"durations": [-1]}, "durations"),
        # Ya no hay subcarpeta de salida: se escribe en el propio video.
        ({"output_subfolder": "subtitled"}, "Opciones desconocidas: output_subfolder"),
        ({"otra": 1}, "Opciones desconocidas: otra"),
    ],
)
def test_invalid_options(extra, message):
    raw = {"base_folder": "C:/x", "pairs": [{"video": "a.mp4", "subtitle": "a.srt"}], **extra}
    with pytest.raises(ValueError, match=message):
        EmbedSubtitlesOptions.from_dict(raw)


# ── Emparejamiento ───────────────────────────────────────────────────────────


def test_pairs_by_stem_ignoring_case_and_reports_the_leftovers():
    videos = [Path("v/01 Intro.mp4"), Path("v/02.mp4"), Path("v/03.mp4")]
    subs = [Path("s/01 intro.srt"), Path("s/03.vtt"), Path("s/99.srt")]
    p = pair_by_stem(videos, subs)
    assert p.pairs == [(videos[0], subs[0]), (videos[2], subs[1])]
    assert p.unmatched_videos == [videos[1]]
    assert p.unmatched_subtitles == [subs[2]]


def test_srt_wins_over_vtt_with_the_same_name():
    subs = [Path("s/a.vtt"), Path("s/a.srt")]
    p = pair_by_stem([Path("v/a.mp4")], subs)
    assert p.pairs == [(Path("v/a.mp4"), Path("s/a.srt"))]
    assert p.unmatched_subtitles == [Path("s/a.vtt")]


# ── Plan ─────────────────────────────────────────────────────────────────────


def test_plan_writes_into_the_video_itself_and_does_not_touch_the_disk(tmp_path):
    pairs = setup(tmp_path, "ep1", "ep2")
    before = sorted(tmp_path.rglob("*"))
    plan = resolve_embed_subtitles(options(tmp_path, pairs, durations=[10, 20]), no_probe)
    assert sorted(tmp_path.rglob("*")) == before
    assert plan.output_dir == tmp_path / "videos"
    assert [f.output for f in plan.files] == [Path(p["video"]) for p in pairs]
    d = plan.to_dict()
    assert [(f["name"], f["subtitle_name"], f["duration"], f["output"]) for f in d["files"]] == [
        ("ep1.mp4", "ep1.srt", 10.0, pairs[0]["video"]),
        ("ep2.mp4", "ep2.srt", 20.0, pairs[1]["video"]),
    ]
    assert d["total_duration"] == 30 and d["language"] == "eng"
    assert d["output_dir"] == str(tmp_path / "videos")
    json.dumps(d)


def test_plan_probes_unknown_durations(tmp_path):
    pairs = setup(tmp_path, "ep1")
    plan = resolve_embed_subtitles(options(tmp_path, pairs, durations=[0]), lambda p: 42.0)
    assert plan.files[0].duration == 42.0


def test_plan_reports_an_unreadable_duration_clearly(tmp_path):
    def broken(path):
        raise ValueError("could not convert string to float: ''")

    with pytest.raises(ValueError, match="No se pudo leer la duración de «ep1.mp4»"):
        resolve_embed_subtitles(options(tmp_path, setup(tmp_path, "ep1")), broken)


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda t, p: {**p, "video": str(t / "videos" / "nope.mp4")}, "No se encontró el archivo «nope.mp4»"),
        (lambda t, p: {**p, "subtitle": str(touch(t / "a.txt"))}, "no es un subtítulo compatible"),
        (lambda t, p: {**p, "video": str(touch(t / "a.wav"))}, "no es un video compatible"),
        (lambda t, p: {**p, "video": str(touch(t / "a.avi"))}, "no admite pistas de subtítulos"),
    ],
)
def test_plan_rejects_bad_inputs(tmp_path, mutate, message):
    [pair] = setup(tmp_path, "ep1")
    with pytest.raises(ValueError, match=message):
        resolve_embed_subtitles(options(tmp_path, [mutate(tmp_path, pair)], durations=[1]), no_probe)


def test_plan_rejects_a_missing_base_folder(tmp_path):
    pairs = setup(tmp_path, "ep1")
    with pytest.raises(ValueError, match="La carpeta base no existe"):
        resolve_embed_subtitles(
            EmbedSubtitlesOptions.from_dict({"base_folder": str(tmp_path / "x"), "pairs": pairs}), no_probe
        )


def test_plan_rejects_the_same_video_twice(tmp_path):
    [a] = setup(tmp_path, "ep1")
    again = {"video": a["video"].upper(), "subtitle": a["subtitle"]}
    with pytest.raises(ValueError, match="está dos veces"):
        resolve_embed_subtitles(options(tmp_path, [a, again], durations=[1, 1]), no_probe)


def test_two_videos_with_the_same_name_in_different_folders_are_fine(tmp_path):
    [a] = setup(tmp_path, "ep1")
    other = touch(tmp_path / "other" / "ep1.mkv")
    plan = resolve_embed_subtitles(
        options(tmp_path, [a, {"video": str(other), "subtitle": a["subtitle"]}], durations=[1, 1]), no_probe
    )
    assert [f.output for f in plan.files] == [Path(a["video"]), other]


def test_plan_rejects_a_temp_path_too_long(tmp_path):
    folder = tmp_path / "v"
    # El video cabe justo; su temporal (.part) no.
    stem = "n" * (SAFE_PATH_LIMIT - len(str(folder)) - len("/.mp4"))
    video = folder / f"{stem}.mp4"
    assert len(str(video)) == SAFE_PATH_LIMIT
    try:
        touch(video)
    except OSError:
        pytest.skip("este sistema no admite rutas tan largas")
    sub = touch(tmp_path / "s.srt", SRT)
    with pytest.raises(ValueError, match="demasiado larga"):
        resolve_embed_subtitles(
            options(tmp_path, [{"video": str(video), "subtitle": str(sub)}], durations=[1]), no_probe
        )


# ── Comandos ─────────────────────────────────────────────────────────────────


def test_command_writes_a_temp_next_to_the_video_with_a_tagged_mov_text_track(tmp_path):
    plan = resolve_embed_subtitles(options(tmp_path, setup(tmp_path, "ep1"), language="spa", durations=[5]), no_probe)
    [cmd] = EmbedSubtitlesAction().build_commands(plan)
    item = plan.files[0]
    assert cmd.duration == 5 and cmd.output == item.video and cmd.label == "ep1.mp4"
    assert item.temp == item.video.with_name("ep1.mp4.part")
    assert cmd.args == [
        "-y", "-i", str(item.video), "-i", str(item.subtitle),
        "-map", "0:v", "-map", "0:a?", "-map", "1:0",
        "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
        "-metadata:s:s:0", "language=spa", "-disposition:s:0", "default",
        "-f", "mp4", str(item.temp),
    ]


@pytest.mark.parametrize(
    "ext, muxer, codec",
    [(".mp4", "mp4", "mov_text"), (".MOV", "mov", "mov_text"), (".mkv", "matroska", "srt"), (".webm", "webm", "webvtt")],
)
def test_each_container_gets_its_own_subtitle_codec(tmp_path, ext, muxer, codec):
    video = touch(tmp_path / "videos" / f"ep1{ext}")
    sub = touch(tmp_path / "ep1.srt", SRT)
    plan = resolve_embed_subtitles(options(tmp_path, [{"video": str(video), "subtitle": str(sub)}], durations=[1]), no_probe)
    args = EmbedSubtitlesAction.build_args(plan.files[0], "eng")
    assert args[args.index("-c:s") + 1] == codec and args[args.index("-f") + 1] == muxer


def test_finalize_replaces_the_original_with_the_temp(tmp_path):
    plan = resolve_embed_subtitles(options(tmp_path, setup(tmp_path, "ep1"), durations=[5]), no_probe)
    [cmd] = EmbedSubtitlesAction().build_commands(plan)
    item = plan.files[0]
    item.temp.write_text("con subs", encoding="utf-8")
    cmd.finalize()
    assert item.video.read_text(encoding="utf-8") == "con subs" and not item.temp.exists()


def test_finalize_without_a_temp_fails_and_keeps_the_original(tmp_path):
    plan = resolve_embed_subtitles(options(tmp_path, setup(tmp_path, "ep1"), durations=[5]), no_probe)
    [cmd] = EmbedSubtitlesAction().build_commands(plan)
    with pytest.raises(ValueError, match="No se pudo reemplazar «ep1.mp4»"):
        cmd.finalize()
    assert plan.files[0].video.read_text(encoding="utf-8") == "x"


def test_remove_temps_deletes_only_the_leftover_temps(tmp_path):
    plan = resolve_embed_subtitles(options(tmp_path, setup(tmp_path, "ep1", "ep2"), durations=[1, 1]), no_probe)
    plan.files[0].temp.write_text("a medias", encoding="utf-8")
    remove_temps(plan)
    assert not plan.files[0].temp.exists()
    assert all(f.video.exists() for f in plan.files)


# ── API ──────────────────────────────────────────────────────────────────────


@pytest.fixture
def api():
    from api import AudioToolsAPI

    return AudioToolsAPI()


def test_api_scan_pairs_videos_with_the_subtitle_folder(api, tmp_path):
    assert api.scan_embed_subtitles(str(tmp_path))["error"] == "No existe la carpeta ./videos"
    touch(tmp_path / "videos" / "a.mp4")
    assert api.scan_embed_subtitles(str(tmp_path))["error"] == "No existe la carpeta ./transcriptions/english"

    touch(tmp_path / "videos" / "b.mp4")
    touch(tmp_path / "videos" / "notes.txt")
    touch(tmp_path / "transcriptions" / "spanish" / "a.srt")
    result = api.scan_embed_subtitles(str(tmp_path), "spanish")
    assert result == {
        "pairs": [{"video": str(tmp_path / "videos" / "a.mp4"),
                   "subtitle": str(tmp_path / "transcriptions" / "spanish" / "a.srt")}],
        "unmatched_videos": [str(tmp_path / "videos" / "b.mp4")],
        "unmatched_subtitles": [],
        "error": None,
    }


def test_api_pair_and_plan_never_raise(api, tmp_path):
    paired = api.pair_embed_subtitles(["v/a.mp4"], ["s/A.srt"])
    assert paired["pairs"] == [{"video": str(Path("v/a.mp4")), "subtitle": str(Path("s/A.srt"))}]
    assert "error" in api.plan_embed_subtitles({"base_folder": str(tmp_path), "pairs": []})
    plan = api.plan_embed_subtitles({"base_folder": str(tmp_path), "pairs": setup(tmp_path, "ep1"), "durations": [3]})
    assert plan["files"][0]["output_name"] == "ep1.mp4"


# ── ffmpeg real ──────────────────────────────────────────────────────────────


def _find(configured, name):
    configured = Path(str(configured))
    if configured.exists():
        return configured
    found = shutil.which(name)
    return Path(found) if found else None


FFMPEG = _find(config.FFMPEG_BIN, "ffmpeg")
FFPROBE = _find(config.FFPROBE_BIN, "ffprobe")


@pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg/ffprobe no disponibles")
def test_real_ffmpeg_adds_the_track_to_the_video_itself(tmp_path):
    video = tmp_path / "videos" / "ep1.mp4"
    video.parent.mkdir(parents=True)
    made = subprocess.run(
        [str(FFMPEG), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=1:d=2",
         "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(video)],
        capture_output=True, creationflags=NO_WINDOW,
    )
    if made.returncode != 0:
        pytest.skip("este ffmpeg no puede generar el video de prueba")
    sub = touch(tmp_path / "transcriptions" / "english" / "ep1.srt", SRT)

    def embed(language):
        plan = resolve_embed_subtitles(
            options(tmp_path, [{"video": str(video), "subtitle": str(sub)}], language=language, durations=[2]),
            no_probe,
        )
        events, finished = [], threading.Event()

        def emit(name, detail):
            events.append((name, detail))
            if name == "audiotools:done":
                finished.set()

        run_ffmpeg_commands(FFmpegRunner(FFMPEG), EmbedSubtitlesAction().build_commands(plan),
                            JobEvents(emit, "embed_subtitles", "j"), cleanup=lambda: remove_temps(plan))
        assert finished.wait(60)
        done = [d for n, d in events if n == "audiotools:done"][0]
        assert done["success"] is True, events
        return json.loads(subprocess.run(
            [str(FFPROBE), "-v", "error", "-show_entries", "stream=codec_type,codec_name:stream_tags=language",
             "-of", "json", str(video)],
            capture_output=True, text=True, creationflags=NO_WINDOW,
        ).stdout)

    probe = embed("eng")
    kinds = {(s["codec_type"], s["codec_name"]) for s in probe["streams"]}
    assert {("video", "h264"), ("audio", "aac"), ("subtitle", "mov_text")} <= kinds
    [subtitle] = [s for s in probe["streams"] if s["codec_type"] == "subtitle"]
    assert subtitle["tags"]["language"] == "eng"
    # Ni copia ni temporal: en la carpeta sigue habiendo un solo archivo.
    assert sorted(p.name for p in video.parent.iterdir()) == ["ep1.mp4"]

    # Volver a incrustar reemplaza la pista (no se acumulan).
    probe = embed("spa")
    subtitles = [s for s in probe["streams"] if s["codec_type"] == "subtitle"]
    assert [s["tags"]["language"] for s in subtitles] == ["spa"]
