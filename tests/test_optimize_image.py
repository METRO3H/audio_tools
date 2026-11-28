"""Optimizar imagen: opciones, plan, runner (con y sin Pillow real) y la API pública."""
import json
import os
import re
import threading

import pytest
from PIL import Image

from core.actions.optimize_image import (
    ACTION_OPTIMIZE,
    ACTION_REUSE,
    ACTION_SKIP,
    OptimizeImageRunner,
    resolve_optimize_image,
)
from core.filenames import SAFE_PATH_LIMIT
from core.models import OPTIMIZE_IMAGE_KB_RANGE, OptimizeImageOptions
from tests._fakes import EventCapture, wait_for_done


class Capture(EventCapture):
    TOOL = "optimize_image"


def noisy(path, size=(900, 900)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3)).save(path, "PNG")
    return path


def small(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8)).save(path, "PNG")
    return path


def opts(paths, **extra):
    return OptimizeImageOptions.from_dict({"file_paths": [str(p) for p in paths], **extra})


def run_and_wait(plan, runner=None):
    cap = Capture()
    runner = runner or OptimizeImageRunner()
    runner.run(plan, cap.job_events).join(10)
    wait_for_done(cap)
    return cap, cap.of("audiotools:done")[0]


# ── Opciones ─────────────────────────────────────────────────────────────────


def test_defaults_and_job_id():
    o = OptimizeImageOptions.from_dict({"file_paths": ["a.png"], "job_id": "j-1"})
    assert (o.file_paths, o.max_kb, o.max_bytes, o.job_id) == (["a.png"], 200, 200 * 1024, "j-1")


@pytest.mark.parametrize(
    "raw, message",
    [
        ("x", "objeto"),
        ({}, "Faltan opciones: file_paths"),
        ({"file_paths": []}, "al menos una imagen"),
        ({"file_paths": ["a.png", ""]}, "lista de rutas"),
        ({"file_paths": "a.png"}, "lista de rutas"),
        ({"file_paths": ["a.png"], "otra": 1}, "Opciones desconocidas: otra"),
        ({"file_paths": ["a.png"], "max_kb": 1.5}, "entero"),
        ({"file_paths": ["a.png"], "max_kb": True}, "entero"),
        ({"file_paths": ["a.png"], "job_id": 3}, "job_id"),
    ],
)
def test_invalid_options_are_rejected_with_a_readable_message(raw, message):
    with pytest.raises(ValueError, match=message):
        OptimizeImageOptions.from_dict(raw)


def test_max_kb_limits_are_inclusive():
    low, high = OPTIMIZE_IMAGE_KB_RANGE
    for ok in (low, high):
        assert OptimizeImageOptions.from_dict({"file_paths": ["a"], "max_kb": ok}).max_kb == ok
    for bad in (low - 1, high + 1):
        with pytest.raises(ValueError, match="max_kb"):
            OptimizeImageOptions.from_dict({"file_paths": ["a"], "max_kb": bad})


# ── Plan ─────────────────────────────────────────────────────────────────────


def test_plan_says_what_happens_to_each_image_without_writing(tmp_path):
    a = small(tmp_path / "images" / "a.png")
    b = noisy(tmp_path / "images" / "b.png")
    c = noisy(tmp_path / "images" / "c.jpg")
    (tmp_path / "images" / "c_opt.jpg").write_bytes(b"ok")
    before = sorted(p.name for p in (tmp_path / "images").iterdir())

    plan = resolve_optimize_image(opts([a, b, c]))

    assert [(f.name, f.action, f.output.name, f.exists) for f in plan.files] == [
        ("a.png", ACTION_SKIP, "a.png", False),
        ("b.png", ACTION_OPTIMIZE, "b_opt.jpg", False),
        ("c.jpg", ACTION_REUSE, "c_opt.jpg", False),
    ]
    assert plan.to_optimize == 1
    assert sorted(p.name for p in (tmp_path / "images").iterdir()) == before


def test_plan_marks_an_opt_that_will_be_overwritten(tmp_path):
    b = noisy(tmp_path / "b.png")
    (tmp_path / "b_opt.jpg").write_bytes(b"x" * (300 * 1024))
    [item] = resolve_optimize_image(opts([b])).files
    assert (item.action, item.exists) == (ACTION_OPTIMIZE, True)


def test_plan_respects_max_kb(tmp_path):
    b = noisy(tmp_path / "b.png", size=(200, 200))
    size_kb = b.stat().st_size // 1024
    assert resolve_optimize_image(opts([b], max_kb=size_kb + 1)).files[0].action == ACTION_SKIP
    assert resolve_optimize_image(opts([b], max_kb=20)).files[0].action == ACTION_OPTIMIZE


def test_plan_to_dict_shape(tmp_path):
    b = noisy(tmp_path / "b.png")
    d = resolve_optimize_image(opts([b])).to_dict()
    assert d["max_bytes"] == 200 * 1024 and d["to_optimize"] == 1
    assert d["files"] == [{
        "index": 0, "name": "b.png", "path": str(b), "size_bytes": b.stat().st_size,
        "action": "optimize", "output": str(tmp_path / "b_opt.jpg"), "output_name": "b_opt.jpg",
        "exists": False,
    }]
    json.dumps(d)


def test_plan_rejects_missing_and_unsupported_files(tmp_path):
    with pytest.raises(ValueError, match="No se encontró el archivo «nope.png»"):
        resolve_optimize_image(opts([tmp_path / "nope.png"]))
    gif = tmp_path / "x.gif"
    gif.write_bytes(b"GIF")
    with pytest.raises(ValueError, match="no es una imagen compatible"):
        resolve_optimize_image(opts([gif]))


def test_plan_rejects_two_images_with_the_same_output(tmp_path):
    a = noisy(tmp_path / "cover.png")
    b = noisy(tmp_path / "cover.webp")
    with pytest.raises(ValueError, match="darían la misma imagen «cover_opt.jpg»|darían la misma imagen"):
        resolve_optimize_image(opts([a, b]))


def test_two_small_images_with_the_same_stem_do_not_collide(tmp_path):
    # Se usan tal cual: no producen ningún _opt.jpg que pueda chocar.
    a = small(tmp_path / "cover.png")
    b = small(tmp_path / "cover.webp")
    assert [f.action for f in resolve_optimize_image(opts([a, b])).files] == [ACTION_SKIP, ACTION_SKIP]


def test_an_image_and_its_existing_opt_can_be_selected_together(tmp_path):
    # cover_opt.jpg ya cumple (se usa tal cual) y cover.png lo reutiliza: nada se escribe, no es
    # un choque. Solo cuentan como choque las salidas que la tool va a producir o reutilizar.
    big = noisy(tmp_path / "cover.png")
    opt = small(tmp_path / "cover_opt.jpg")
    plan = resolve_optimize_image(opts([big, opt]))
    assert [(f.action, f.output) for f in plan.files] == [(ACTION_REUSE, opt), (ACTION_SKIP, opt)]


def test_plan_rejects_an_output_path_too_long_for_windows(tmp_path):
    # La salida (<dir>/<stem>_opt.jpg) queda 1 carácter por encima del límite; la entrada, por debajo.
    stem = "n" * (SAFE_PATH_LIMIT - len(str(tmp_path)) - len("/_opt.jpg") + 1)
    deep = noisy(tmp_path / (stem + ".png"))
    with pytest.raises(ValueError, match="demasiado larga"):
        resolve_optimize_image(opts([deep]))


# ── Runner ───────────────────────────────────────────────────────────────────


def test_runner_optimizes_only_what_the_plan_says_and_reports_progress(tmp_path):
    a = small(tmp_path / "a.png")
    b = noisy(tmp_path / "b.png")
    calls = []

    def fake(path, max_bytes):
        calls.append((path.name, max_bytes))
        out = path.parent / f"{path.stem}_opt.jpg"
        out.write_bytes(b"x" * 10)
        return out

    cap, done = run_and_wait(resolve_optimize_image(opts([a, b])), OptimizeImageRunner(fake))

    assert calls == [("b.png", 200 * 1024)]
    assert cap.names()[0] == "audiotools:start"
    assert cap.of("audiotools:start")[0]["total"] == 2
    assert done["success"] is True and done["cancelled"] is False
    assert "error" not in done and "warning" not in done and done["elapsed"] >= 0
    last = cap.of("audiotools:progress")[-1]
    assert (last["value"], last["completed"], last["total"]) == (1, 2, 2)
    assert all(d["job_id"] == "job-1" for _, d in cap.events)


def test_runner_with_real_pillow_writes_the_opt_file(tmp_path):
    b = noisy(tmp_path / "b.png")
    _, done = run_and_wait(resolve_optimize_image(opts([b])))
    assert done["success"] is True
    assert (tmp_path / "b_opt.jpg").stat().st_size <= 200 * 1024


def test_a_failing_image_does_not_stop_the_rest_and_fails_the_job(tmp_path):
    a = noisy(tmp_path / "a.png")
    b = noisy(tmp_path / "b.png")
    seen = []

    def fake(path, max_bytes):
        seen.append(path.name)
        if path.name == "a.png":
            raise OSError("archivo dañado")
        out = path.parent / f"{path.stem}_opt.jpg"
        out.write_bytes(b"x")
        return out

    cap, done = run_and_wait(resolve_optimize_image(opts([a, b])), OptimizeImageRunner(fake))

    assert seen == ["a.png", "b.png"]
    assert done["success"] is False and done["cancelled"] is False
    assert done["error"] == "No se pudieron optimizar: «a.png»."
    assert any("archivo dañado" in d["message"] for d in cap.of("audiotools:log"))


def test_an_image_that_stays_over_the_limit_finishes_ok_with_a_warning(tmp_path):
    b = noisy(tmp_path / "b.png")

    def fake(path, max_bytes):
        out = path.parent / f"{path.stem}_opt.jpg"
        out.write_bytes(b"x" * (max_bytes + 1))
        return out

    _, done = run_and_wait(resolve_optimize_image(opts([b])), OptimizeImageRunner(fake))
    assert done["success"] is True
    assert re.search(r"No se pudo bajar de 200 kb: «b_opt\.jpg»", done["warning"])


def test_cancel_stops_before_the_next_image(tmp_path):
    a = noisy(tmp_path / "a.png")
    b = noisy(tmp_path / "b.png")
    runner = None
    seen = []

    def fake(path, max_bytes):
        seen.append(path.name)
        runner.cancel()  # el usuario cancela mientras se procesa la primera
        out = path.parent / f"{path.stem}_opt.jpg"
        out.write_bytes(b"x")
        return out

    runner = OptimizeImageRunner(fake)
    _, done = run_and_wait(resolve_optimize_image(opts([a, b])), runner)

    assert seen == ["a.png"]
    assert (done["success"], done["cancelled"]) == (False, True)
    assert "error" not in done


def test_cancel_during_the_last_image_counts_as_success(tmp_path):
    b = noisy(tmp_path / "b.png")
    runner = None

    def fake(path, max_bytes):
        runner.cancel()
        out = path.parent / f"{path.stem}_opt.jpg"
        out.write_bytes(b"x")
        return out

    runner = OptimizeImageRunner(fake)
    _, done = run_and_wait(resolve_optimize_image(opts([b])), runner)
    assert (done["success"], done["cancelled"]) == (True, False)


def test_a_new_run_clears_a_previous_cancel(tmp_path):
    b = noisy(tmp_path / "b.png")
    runner = OptimizeImageRunner()
    runner.cancel()
    _, done = run_and_wait(resolve_optimize_image(opts([b])), runner)
    assert done["success"] is True


# ── API pública ──────────────────────────────────────────────────────────────


class FakeWindow:
    def __init__(self):
        self.events = []
        self.lock = threading.Lock()

    def evaluate_js(self, js):
        m = re.search(r"new CustomEvent\('([^']+)', \{ detail: (.*) \}\)\);$", js, re.S)
        with self.lock:
            self.events.append((m.group(1), json.loads(m.group(2))))

    def done(self):
        for _ in range(200):
            with self.lock:
                found = [d for n, d in self.events if n == "audiotools:done"]
            if found:
                return found[0]
            threading.Event().wait(0.05)
        pytest.fail("el job no terminó a tiempo")


@pytest.fixture
def api_with_window():
    from api import AudioToolsAPI

    api = AudioToolsAPI()
    window = FakeWindow()
    api.set_window(window)
    return api, window


def test_api_plan_never_raises(api_with_window, tmp_path):
    api, _ = api_with_window
    assert api.plan_optimize_image({"file_paths": []}) == {"error": "Selecciona al menos una imagen."}
    b = noisy(tmp_path / "b.png")
    assert api.plan_optimize_image({"file_paths": [str(b)]})["files"][0]["action"] == "optimize"


def test_api_run_reports_invalid_options_as_done_error(api_with_window):
    api, window = api_with_window
    api.run_optimize_image({"file_paths": [], "job_id": "j-9"})
    done = window.done()
    assert done == {
        "job_id": "j-9", "tool": "optimize_image", "success": False, "cancelled": False,
        "error": "Selecciona al menos una imagen.",
    }


def test_api_run_optimizes_and_reports_with_the_job_id(api_with_window, tmp_path):
    api, window = api_with_window
    b = noisy(tmp_path / "b.png")
    api.run_optimize_image({"file_paths": [str(b)], "job_id": "j-1"})
    done = window.done()
    assert done["success"] is True and done["job_id"] == "j-1"
    assert (tmp_path / "b_opt.jpg").is_file()


def test_api_cancel_reaches_the_image_runner(api_with_window):
    api, _ = api_with_window
    api.cancel()
    assert api._image_runner.was_cancelled


def test_scan_images_lists_without_optimizing_and_skips_opt_files(api_with_window, tmp_path):
    api, _ = api_with_window
    assert api.scan_images(str(tmp_path)) == {"files": [], "error": "No existe la carpeta ./images"}

    images = tmp_path / "images"
    big = noisy(images / "b.png")
    small(images / "a.jpg")
    (images / "b_opt.jpg").write_bytes(b"x")
    (images / "notes.txt").write_text("x")
    (images / "sub").mkdir()

    result = api.scan_images(str(tmp_path))
    assert result == {"files": [str(images / "a.jpg"), str(big)], "error": None}
    assert sorted(p.name for p in images.iterdir()) == ["a.jpg", "b.png", "b_opt.jpg", "notes.txt", "sub"]
