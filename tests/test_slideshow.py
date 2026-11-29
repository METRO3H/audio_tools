"""Audio→Video con fondo slideshow: el grafo del clip, las opciones, el plan, el job y ffmpeg real."""
import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

import config
from core import video_encoding
from core.actions import slideshow
from core.actions.audio_to_video import AudioToVideoAction, resolve_audio_to_video
from core.ffmpeg_runner import FFmpegRunner
from core.jobs import PREPARE_SHARE, FfmpegCommand, JobEvents, run_ffmpeg_prepared
from core.models import AudioToVideoOptions
from core.process import NO_WINDOW


def touch(path: Path, content=b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def slideshow_opts(tmp_path, **extra):
    audio = touch(tmp_path / "audios" / "ep1.mp3")
    images = [touch(tmp_path / "images" / n) for n in ("a.png", "b.jpg", "c.webp")]
    raw = {
        "file_paths": [str(audio)],
        "base_folder": str(tmp_path),
        "background_mode": "slideshow",
        "background_images": [str(p) for p in images],
        "fps": 30,
        "resolution": "1920x1080",
        **extra,
    }
    return AudioToVideoOptions.from_dict({k: v for k, v in raw.items() if v is not ...})


# ── Grafo del clip ────────────────────────────────────────────────────────────


def test_loop_duration_is_n_times_the_step():
    assert slideshow.loop_duration(5, 20, 1.5) == 92.5
    assert slideshow.loop_duration(2, 20, 1.5) == 37


def test_a_single_image_loops_for_two_slides_with_motion_and_one_without():
    assert slideshow.loop_duration(1, 20, 1.5) == 40
    assert slideshow.loop_duration(1, 20, 1.5, motion=False) == 20


def test_a_single_image_zooms_in_and_out_without_fading_into_itself():
    f = slideshow.build_filter(1, "1280x720", 24, 10, 1)
    # Sin fundidos ni recorte: un solo tramo de 2·D (480 cuadros) que es directamente la salida.
    assert "xfade" not in f and "split[s0a]" not in f
    assert "loop=loop=479:size=1" in f and f.endswith("trim=end_frame=480,setpts=PTS-STARTPTS,fps=24,format=yuv420p[out]")
    assert f.count("perspective=") == 1 and "cos(2*PI*in/480)" in f
    still = slideshow.build_filter(1, "1280x720", 24, 10, 1, motion=False)
    assert "perspective" not in still and "xfade" not in still and "loop=loop=239:size=1" in still


def test_the_single_image_motion_is_seamless_and_stays_inside_the_frame():
    import math

    z_expr, x_expr, y_expr = slideshow._breathing_window(480)

    def ev(e, frame):
        return eval(e.replace("in", str(frame)), {"W": 1920.0, "H": 1080.0, "cos": math.cos, "PI": math.pi,
                                                  "__builtins__": {}})

    zooms = [ev(z_expr, n) for n in range(480)]
    assert zooms[0] == 1.0 and math.isclose(max(zooms), 1.1) and zooms.index(max(zooms)) == 240
    # El cuadro que seguiría al último es igual al primero: el loop no salta.
    assert math.isclose(ev(z_expr, 480), zooms[0])
    # Paso pequeño y parejo en todo el recorrido, incluido el empalme (último → primero).
    steps = [abs(b - a) for a, b in zip(zooms, zooms[1:] + [zooms[0]])]
    assert max(steps) < 0.001
    for n in (0, 120, 240, 479):
        z, x = ev(z_expr, n), ev(x_expr, n)
        assert -1e-9 <= x and x + 1920 / z <= 1920 + 1e-9


def test_the_filter_closes_the_loop_on_the_first_image():
    f = slideshow.build_filter(3, "1920x1080", 30, 20, 1.5)
    # Cada imagen → 600 cuadros (20 s a 30 fps) al tamaño final, con fps constante para xfade.
    for i in range(3):
        assert f"[{i}:v]" in f
        assert f"[f{i}]format=yuv444p,loop=loop=599:size=1,setpts=N/30/TB," in f
        assert f"trim=end_frame=600,setpts=PTS-STARTPTS,fps=30,format=yuv420p[s{i}]" in f
    assert "[s0]split[s0a][s0z]" in f
    # Fundidos en 18.5, 37, 55.5: S1 → S2 → S3 → S1 otra vez.
    assert "[s0a][s1]xfade=transition=fade:duration=1.5:offset=18.5[x1]" in f
    assert "[x1][s2]xfade=transition=fade:duration=1.5:offset=37[x2]" in f
    assert "[x2][s0z]xfade=transition=fade:duration=1.5:offset=55.5[x3]" in f
    # Se recorta de T a T + N·(D−T): primer y último cuadro son S1 en su segundo T.
    assert f.endswith("[x3]trim=start=1.5:duration=55.5,setpts=PTS-STARTPTS[out]")


def test_fit_blur_overlays_on_a_blurred_copy_and_crop_fills():
    blur = slideshow.build_filter(1, "1280x720", 24, 10, 1, fit="blur")
    # El fondo se difumina a la mitad de tamaño y se estira al final; la imagen va encima, entera.
    assert "scale=640:360:force_original_aspect_ratio=increase,crop=640:360,gblur=sigma=10,scale=1280:720" in blur
    assert "scale=1280:720:force_original_aspect_ratio=decrease" in blur and "overlay" in blur
    crop = slideshow.build_filter(1, "1280x720", 24, 10, 1, fit="crop")
    assert "gblur" not in crop and "force_original_aspect_ratio=increase,crop=1280:720" in crop


def test_motion_alternates_zoom_and_pan_with_subpixel_interpolation():
    f = slideshow.build_filter(4, "1280x720", 24, 10, 1)
    assert "zoompan" not in f  # recorta en enteros: el movimiento lento va a saltos
    assert f.count("perspective=") == 4 and f.count("interpolation=cubic:eval=frame") == 4
    # 1ª: acercar, centrado (la ventana se achica alrededor del centro).
    assert "x0='((W-W/(1+0.1*(in/239)))/2)'" in f
    # 2ª: desplazar a la derecha con zoom fijo.
    assert "x0='((W-W/1.1)*(in/239))'" in f
    # 3ª: alejar, centrado.
    assert "x0='((W-W/(1+0.1*(1-(in/239))))/2)'" in f
    # 4ª: desplazar a la izquierda.
    assert "x0='((W-W/1.1)*(1-(in/239)))'" in f
    # La ventana mantiene la proporción del cuadro: el lado derecho y el de abajo usan el mismo zoom.
    assert "x1='((W-W/1.1)*(in/239))+W/1.1'" in f and "y2='((H-H/1.1)/2)+H/1.1'" in f


def test_without_motion_the_image_is_still():
    still = slideshow.build_filter(2, "1280x720", 24, 10, 1, motion=False)
    assert "perspective" not in still and "zoompan" not in still
    assert "loop=loop=239:size=1" in still


@pytest.mark.parametrize("pattern", range(4))
def test_the_window_always_stays_inside_the_frame(pattern):
    import math

    z_expr, x_expr, y_expr = slideshow._window(pattern, 240)
    for frame in (0, 60, 120, 239):
        env = {"W": 1920.0, "H": 1080.0, "__builtins__": {}}
        def ev(e):
            return eval(e.replace("in", str(frame)), env)
        z, x, y = ev(z_expr), ev(x_expr), ev(y_expr)
        assert 1.0 - 1e-9 <= z <= 1.1 + 1e-9
        assert -1e-9 <= x and x + 1920 / z <= 1920 + 1e-9
        assert -1e-9 <= y and y + 1080 / z <= 1080 + 1e-9
        assert math.isclose(y, (1080 - 1080 / z) / 2)


def test_no_images_is_an_error():
    with pytest.raises(ValueError, match="al menos una imagen"):
        slideshow.build_filter(0, "1280x720", 24, 10, 1)


def test_loop_and_mux_args():
    loop = slideshow.build_loop_args(
        [Path("a.png"), Path("b.png")], Path("w/loop.mp4"), "1280x720", 24, 10, 1, True, "blur",
        ["-c:v", "libx264", "-crf", "23"],
    )
    assert loop[:5] == ["-y", "-i", "a.png", "-i", "b.png"]
    assert loop[loop.index("-map") + 1] == "[out]"
    # Un keyframe cada 10 s (240 cuadros a 24 fps): uno por segundo hacía el clip ~70 % más pesado.
    assert loop[-8:] == ["-crf", "23", "-r", "24", "-g", "240", "-an", str(Path("w/loop.mp4"))]
    mux = slideshow.build_mux_args(Path("w/loop.mp4"), Path("a.mp3"), Path("v/a.mp4"), copy_audio=False)
    assert mux == [
        "-y", "-stream_loop", "-1", "-i", str(Path("w/loop.mp4")), "-i", "a.mp3",
        "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-shortest", str(Path("v/a.mp4")),
    ]


# ── Opciones ─────────────────────────────────────────────────────────────────


def test_slideshow_defaults_and_config(tmp_path):
    o = slideshow_opts(tmp_path)
    assert (o.background_mode, o.slide_seconds, o.transition_seconds, o.motion, o.fit) == ("slideshow", 20.0, 1.5, True, "blur")
    cfg = o.to_config()
    assert cfg.slideshow and [p.name for p in cfg.background_images] == ["a.png", "b.jpg", "c.webp"]


def test_image_mode_ignores_the_slideshow_images(tmp_path):
    o = slideshow_opts(tmp_path, background_mode="image", fps=1)
    assert not o.to_config().slideshow


@pytest.mark.parametrize(
    "extra, message",
    [
        ({"background_images": []}, "al menos una imagen"),
        ({"background_images": ["a.png", ""]}, "lista de rutas"),
        ({"background_mode": "video"}, "background_mode"),
        ({"fps": 1}, "al menos 24 fps"),
        ({"slide_seconds": 2}, "slide_seconds"),
        ({"transition_seconds": 0.1}, "transition_seconds"),
        ({"slide_seconds": 4, "transition_seconds": 2}, "menos de la mitad"),
        ({"motion": "si"}, "motion"),
        ({"fit": "stretch"}, "fit"),
        ({"background_image": "x.png"}, "no en «background_image»"),
    ],
)
def test_invalid_slideshow_options(tmp_path, extra, message):
    with pytest.raises(ValueError, match=message):
        slideshow_opts(tmp_path, **extra)


def test_capabilities_expose_the_slideshow_limits():
    caps = video_encoding.as_config()["slideshow"]
    assert caps["min_fps"] == 24 and caps["fits"] == ["blur", "crop"]
    assert caps["defaults"] == {"fps": 30, "resolution": "1920x1080", "slide_seconds": 20.0,
                                "transition_seconds": 1.5, "motion": True, "fit": "blur"}


# ── Plan y comandos ──────────────────────────────────────────────────────────


def test_plan_reports_the_slideshow_and_rejects_missing_images(tmp_path):
    opts = slideshow_opts(tmp_path)
    inputs = resolve_audio_to_video(opts, lambda p: 60.0)
    plan = AudioToVideoAction().plan(inputs.config, inputs.durations)
    d = plan.to_dict()
    assert d["slideshow"]["loop_duration"] == 55.5 and len(d["slideshow"]["images"]) == 3
    json.dumps(d)

    (tmp_path / "images" / "b.jpg").unlink()
    with pytest.raises(ValueError, match="No se encontró la imagen «b.jpg»"):
        resolve_audio_to_video(opts, lambda p: 60.0)


def test_plan_rejects_a_non_image(tmp_path):
    txt = touch(tmp_path / "images" / "notas.txt")
    opts = slideshow_opts(tmp_path)
    opts.background_images.append(str(txt))
    with pytest.raises(ValueError, match="no es una imagen compatible"):
        resolve_audio_to_video(opts, lambda p: 60.0)


def test_static_plan_has_no_slideshow(tmp_path):
    opts = slideshow_opts(tmp_path, background_mode="image", fps=1)
    inputs = resolve_audio_to_video(opts, lambda p: 60.0)
    assert AudioToVideoAction().plan(inputs.config, inputs.durations).to_dict()["slideshow"] is None


def test_build_slideshow_always_encodes_the_clip_with_x264_and_copies_it_per_audio(tmp_path):
    # Aunque el encoder elegido sea NVENC: el clip es corto, pero se repite durante horas.
    opts = slideshow_opts(tmp_path, encoder="nvidia", preset="p4", crf=20, copy_audio=True)
    inputs = resolve_audio_to_video(opts, lambda p: 60.0)
    action = AudioToVideoAction()
    plan = action.plan(inputs.config, inputs.durations)
    prepare, commands = action.build_slideshow(inputs.config, plan, tmp_path / "work")

    assert prepare.output == tmp_path / "work" / "slideshow_loop.mp4" and prepare.duration == 55.5
    args = prepare.args
    assert args[args.index("-c:v") + 1] == "libx264"
    assert args[args.index("-crf") + 1] == "20" and args[args.index("-preset") + 1] == "slow"
    assert args[args.index("-pix_fmt") + 1] == "yuv420p"
    assert "-cq" not in args and "-tune" not in args and "h264_nvenc" not in args
    [cmd] = commands
    assert cmd.output == tmp_path / "videos" / "ep1.mp4" and cmd.duration == 60.0
    assert cmd.args[:4] == ["-y", "-stream_loop", "-1", "-i"] and "copy" in cmd.args

    with pytest.raises(ValueError, match="build_slideshow"):
        action.build_commands(inputs.config, plan)


# ── Job con comando previo (fake runner) ─────────────────────────────────────


class FakeRunner:
    def __init__(self, prepare_ok=True, cancel_after_prepare=False):
        self.prepare_ok = prepare_ok
        self.cancel_after_prepare = cancel_after_prepare
        self.was_cancelled = False
        self.sequential = None

    def run(self, args, on_log, on_done, on_progress=None, duration=None):
        on_progress(0.5)
        if self.cancel_after_prepare:
            self.was_cancelled = True
        on_done(self.prepare_ok)

    def run_sequential(self, args_list, on_log, on_done, on_progress, on_file_start, on_file_done, durations):
        self.sequential = args_list
        for i in range(len(args_list)):
            on_file_start(i)
            on_progress(0.5)
            on_file_done(i)
        on_done(True)


def recorder():
    events = []
    return events, JobEvents(lambda n, d: events.append((n, d)), "audio_to_video", "j")


def cmds(n):
    return [FfmpegCommand([f"c{i}"], duration=10, label=f"a{i}") for i in range(n)]


def test_prepared_job_runs_the_clip_first_and_scales_the_progress():
    events, job = recorder()
    cleaned = []
    runner = FakeRunner()
    run_ffmpeg_prepared(runner, FfmpegCommand(["loop"], duration=50, label="slideshow"), cmds(2), job,
                        cleanup=lambda: cleaned.append(True))
    names = [n for n, _ in events]
    assert names[0] == "audiotools:start" and events[0][1]["total"] == 2
    progress = [d for n, d in events if n == "audiotools:progress"]
    assert progress[0]["value"] == pytest.approx(PREPARE_SHARE * 0.5) and progress[0]["completed"] == 0
    assert progress[-1]["value"] == pytest.approx(1.0) and progress[-1]["completed"] == 2
    assert runner.sequential == [["c0"], ["c1"]]
    assert cleaned == [True]
    assert events[-1] == ("audiotools:done", {"job_id": "j", "tool": "audio_to_video", "success": True, "cancelled": False})


def test_the_shared_clip_reports_its_own_progress_apart_from_the_videos():
    events, job = recorder()
    run_ffmpeg_prepared(FakeRunner(), FfmpegCommand(["loop"], duration=50, label="Clip del slideshow"), cmds(2), job)
    # `start` nombra el paso previo, para que la UI lo muestre como una fila propia.
    assert events[0][1]["prepare"] == "Clip del slideshow"
    progress = [d for n, d in events if n == "audiotools:progress"]
    during = [d for d in progress if "prepare_progress" in d]
    after = [d for d in progress if "prepare_progress" not in d]
    assert [d["prepare_progress"] for d in during] == [0.5]
    assert all(d["file_progress"] == 0 and d["completed"] == 0 for d in during)
    # Los videos ya no llevan el avance del clip: que falte significa que el clip terminó.
    assert after and after[0]["file_index"] == 0 and after[-1]["completed"] == 2


def test_plain_jobs_do_not_announce_a_previous_step():
    events, job = recorder()
    job.start(3)
    job.progress(0.5, 1, 0.5, 1, 3)
    assert "prepare" not in events[0][1] and "prepare_progress" not in events[1][1]


def test_a_failed_clip_skips_the_videos_and_still_cleans_up():
    events, job = recorder()
    cleaned = []
    runner = FakeRunner(prepare_ok=False)
    run_ffmpeg_prepared(runner, FfmpegCommand(["loop"]), cmds(2), job, cleanup=lambda: cleaned.append(True))
    assert runner.sequential is None and cleaned == [True]
    assert events[-1][1]["success"] is False


def test_cancelling_right_after_the_clip_does_not_make_the_videos():
    events, job = recorder()
    runner = FakeRunner(cancel_after_prepare=True)
    run_ffmpeg_prepared(runner, FfmpegCommand(["loop"]), cmds(1), job)
    assert runner.sequential is None
    assert (events[-1][1]["success"], events[-1][1]["cancelled"]) == (False, True)


def test_a_broken_cleanup_does_not_swallow_done():
    events, job = recorder()

    def boom():
        raise OSError("en uso")

    run_ffmpeg_prepared(FakeRunner(), FfmpegCommand(["loop"]), cmds(1), job, cleanup=boom)
    assert events[-1][0] == "audiotools:done" and events[-1][1]["success"] is True


def test_prepared_job_needs_commands():
    _, job = recorder()
    with pytest.raises(ValueError, match="No hay nada que procesar"):
        run_ffmpeg_prepared(FakeRunner(), FfmpegCommand(["loop"]), [], job)


# ── ffmpeg real ──────────────────────────────────────────────────────────────


def _find(configured, name):
    configured = Path(str(configured))
    if configured.exists():
        return configured
    found = shutil.which(name)
    return Path(found) if found else None


FFMPEG = _find(config.FFMPEG_BIN, "ffmpeg")
FFPROBE = _find(config.FFPROBE_BIN, "ffprobe")


def _ff(*args):
    return subprocess.run([str(FFMPEG), "-v", "error", "-y", *args], capture_output=True, creationflags=NO_WINDOW)


def _probe(path):
    out = subprocess.run(
        [str(FFPROBE), "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
         "-of", "json", str(path)],
        capture_output=True, text=True, creationflags=NO_WINDOW,
    ).stdout
    return json.loads(out)


@pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg/ffprobe no disponibles")
def test_real_slideshow_videos_cover_each_audio(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    assert _ff("-f", "lavfi", "-i", "testsrc=size=300x500:rate=1", "-frames:v", "1", str(images / "a.png")).returncode == 0
    assert _ff("-f", "lavfi", "-i", "mandelbrot=size=600x300:rate=1", "-frames:v", "1", str(images / "b.jpg")).returncode == 0
    audios = tmp_path / "audios"
    audios.mkdir()
    for name, seconds in (("uno.mp3", 7), ("dos.mp3", 3)):
        if _ff("-f", "lavfi", "-i", f"sine=duration={seconds}", "-c:a", "libmp3lame", str(audios / name)).returncode != 0:
            pytest.skip("este ffmpeg no genera mp3")

    opts = AudioToVideoOptions.from_dict({
        "file_paths": [str(audios / "uno.mp3"), str(audios / "dos.mp3")],
        "base_folder": str(tmp_path),
        "background_mode": "slideshow",
        "background_images": [str(images / "a.png"), str(images / "b.jpg")],
        "fps": 24, "resolution": "1280x720", "slide_seconds": 3, "transition_seconds": 0.75,
        "preset": "ultrafast",
    })
    from core.media_info import get_duration

    inputs = resolve_audio_to_video(opts, lambda p: get_duration(FFPROBE, p))
    action = AudioToVideoAction()
    plan = action.plan(inputs.config, inputs.durations)
    plan.output_dir.mkdir(parents=True, exist_ok=True)
    work = tmp_path / "work"
    work.mkdir()
    prepare, commands = action.build_slideshow(inputs.config, plan, work)

    events, finished = [], threading.Event()

    def emit(name, detail):
        events.append((name, detail))
        if name == "audiotools:done":
            finished.set()

    run_ffmpeg_prepared(FFmpegRunner(FFMPEG), prepare, commands, JobEvents(emit, "audio_to_video", "j"),
                        cleanup=lambda: shutil.rmtree(work))
    assert finished.wait(120)
    done = [d for n, d in events if n == "audiotools:done"][0]
    assert done["success"] is True, [d for n, d in events if n == "audiotools:log"][-5:]
    assert not work.exists()  # el clip temporal se borró

    for item, seconds in zip(plan.files, (7, 3)):
        info = _probe(item.output)
        kinds = {s["codec_type"] for s in info["streams"]}
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        assert kinds == {"video", "audio"} and (video["width"], video["height"]) == (1280, 720)
        # Cortar el clip copiado no necesita keyframes: el video dura lo que su audio.
        assert seconds - 0.2 <= float(info["format"]["duration"]) <= seconds + 0.2
