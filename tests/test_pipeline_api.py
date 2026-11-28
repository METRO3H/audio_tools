"""API del pipeline en api.py: catálogo, plantillas, vista previa, ejecución real de punta a punta."""
import json
import os
import re
import threading
import time

import pytest
from PIL import Image

import config
from core.pipeline.defaults import asmr_template


class FakeWindow:
    title = "Audio Tools (test)"

    def __init__(self):
        self.events = []
        self.lock = threading.Lock()

    def evaluate_js(self, js):
        m = re.search(r"new CustomEvent\('([^']+)', \{ detail: (.*) \}\)\);$", js, re.S)
        with self.lock:
            self.events.append((m.group(1), json.loads(m.group(2))))

    def of(self, name):
        with self.lock:
            return [d for n, d in self.events if n == name]


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PIPELINES_DIR", tmp_path / "_pipelines")
    from api import AudioToolsAPI

    a = AudioToolsAPI()
    a.set_window(FakeWindow())
    monkeypatch.setattr("core.pipeline.notify.flash_and_beep", lambda hwnd: False)
    return a


def image_only_template():
    return {
        "schema_version": 1, "id": "img", "name": "Solo imagen",
        "sources": [{"id": "img", "label": "Imágenes", "kind": "image", "rule": "folder", "folder": "images"}],
        "steps": [{"id": "opt", "tool": "optimize_image", "label": "", "target": "local",
                   "on_existing": "skip", "inputs": {"image": "source:img"}, "params": {"max_kb": 200}, "ui": {}}],
    }


def noisy(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.frombytes("RGB", (700, 700), os.urandom(700 * 700 * 3)).save(path, "PNG")
    return path


def wait_run(api, run_id):
    for _ in range(200):
        run = api.get_pipeline_run(run_id)
        if run and run["state"] != "running" and not api._pipeline.running:
            return run
        time.sleep(0.05)
    pytest.fail("el pipeline no terminó")


def test_catalog_lists_the_tools_and_a_valid_reference_template(api):
    cat = api.get_pipeline_catalog()
    assert cat["schema_version"] == 1
    assert [t["id"] for t in cat["tools"]] == ["translate_filenames", "optimize_image", "audio_to_video", "transcribe", "translate", "embed_subtitles"]
    translate = next(t for t in cat["tools"] if t["id"] == "translate")
    assert translate["remote"] == "translation" and translate["run_params"] == ["raw_title", "raw_publisher_info"]
    assert api.validate_pipeline(cat["default_template"])["issues"][0]["message"].endswith("Elige un modelo de traducción.")


def test_templates_crud(api):
    assert api.list_pipeline_templates() == []
    saved = api.save_pipeline_template(asmr_template())
    assert saved["ok"] is True and any(i["level"] == "error" for i in saved["issues"])  # se guarda a medias
    assert [t["id"] for t in api.list_pipeline_templates()] == ["asmr"]
    assert api.get_pipeline_template("asmr")["steps"][0]["tool"] == "transcribe"
    assert api.get_pipeline_template("../x") is None
    assert api.delete_pipeline_template("asmr") is True
    assert api.delete_pipeline_template("../x") is False


def test_invalid_shapes_come_back_as_errors(api):
    assert "error" in api.save_pipeline_template({"id": "x"})
    assert "error" in api.validate_pipeline(None)
    assert "error" in api.preview_pipeline({"schema_version": 9}, "C:/")
    assert "error" in api.run_pipeline("x")
    assert "error" in api.resume_pipeline("nope")


def test_run_refuses_a_pipeline_with_errors(api, tmp_path):
    result = api.run_pipeline({"template": asmr_template(), "base_folder": str(tmp_path)})
    assert result["error"].startswith("El pipeline tiene errores:")
    assert api.get_active_pipeline_run() is None


def test_run_params_must_be_texts(api, tmp_path):
    noisy(tmp_path / "images" / "a.png")
    result = api.run_pipeline({"template": image_only_template(), "base_folder": str(tmp_path), "run_params": {"raw_title": 3}})
    assert "textos" in result["error"]


def test_a_real_pipeline_runs_end_to_end_through_the_api(api, tmp_path):
    noisy(tmp_path / "images" / "a.png")
    noisy(tmp_path / "images" / "b.png")

    preview = api.preview_pipeline(image_only_template(), str(tmp_path))
    assert [i for i in preview["issues"] if i["level"] == "error"] == []
    assert len(preview["sources"]["img"]["files"]) == 2

    started = api.run_pipeline({"template": image_only_template(), "base_folder": str(tmp_path)})
    run = wait_run(api, started["run_id"])

    assert run["state"] == "ok", run
    assert (tmp_path / "images" / "a_opt.jpg").exists() and (tmp_path / "images" / "b_opt.jpg").exists()
    step = run["steps"][0]
    assert [i["state"] for i in step["items"]] == ["ok", "ok"]
    window = api._window
    assert window.of("audiotools:pipeline:run")[-1]["run"]["state"] == "ok"
    # Los eventos del job del paso llegan con su job_id (la UI muestra su progreso).
    assert any(d.get("job_id") == step["job_id"] for d in window.of("audiotools:done"))
    assert api.list_pipeline_runs()[0]["run_id"] == started["run_id"]

    # Segunda vez: todo está hecho, se omite sin llamar a la tool.
    again = wait_run(api, api.run_pipeline({"template": image_only_template(), "base_folder": str(tmp_path)})["run_id"])
    assert again["steps"][0]["state"] == "skipped"


def test_a_failing_real_step_alerts(api, tmp_path):
    bad = tmp_path / "images" / "roto.png"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"no es una imagen" * 20000)  # pesa > 200 kb: se intentará optimizar y fallará
    run = wait_run(api, api.run_pipeline({"template": image_only_template(), "base_folder": str(tmp_path)})["run_id"])
    assert run["state"] == "failed"
    alert = api._window.of("audiotools:pipeline:alert")[0]
    assert alert["step_id"] == "opt" and "roto.png" in alert["message"]


def test_cancel_goes_to_the_pipeline_when_one_is_running(api, monkeypatch):
    calls = []
    monkeypatch.setattr(api._pipeline, "cancel", lambda: calls.append("pipeline"))
    monkeypatch.setattr(api, "_cancel_tools", lambda: calls.append("tools"))
    monkeypatch.setattr(type(api._pipeline), "running", property(lambda self: True))
    api.cancel()
    assert calls == ["pipeline"]
    monkeypatch.setattr(type(api._pipeline), "running", property(lambda self: False))
    api.cancel()
    assert calls == ["pipeline", "tools"]


def test_the_frontend_catalog_fixture_matches_the_backend(api):
    # frontend/tests/features/pipelineCatalog.json alimenta los tests de la UI del Pipeline: si el
    # catálogo cambia, regenerarlo (json.dumps(api.get_pipeline_catalog(), ensure_ascii=False, indent=2)).
    from pathlib import Path

    fixture = Path(__file__).resolve().parent.parent / "frontend" / "tests" / "features" / "pipelineCatalog.json"
    assert json.loads(fixture.read_text(encoding="utf-8")) == api.get_pipeline_catalog()


def test_pipeline_event_names_match_the_frontend_listeners():
    # Igual que test_translation_event_sync: los nombres van como literales en addEventListener.
    from pathlib import Path

    from core.pipeline.runner import EVENT_ALERT, EVENT_RUN

    src = (Path(__file__).resolve().parent.parent / "frontend" / "src" / "features" / "pipeline" / "pipelineState.svelte.js").read_text(encoding="utf-8")
    listened = set(re.findall(r'addEventListener\("([^"]+)"', src))
    assert {EVENT_RUN, EVENT_ALERT} <= listened


# ── remote_target: un mediador que todavía está soltando el paso anterior ──


def _host_with(api, answers, monkeypatch):
    from api import _PipelineHost

    seq = list(answers)
    monkeypatch.setattr(api, "check_remote_translation_server", lambda: seq.pop(0) if len(seq) > 1 else seq[0])
    host = _PipelineHost(api)
    host._sleep = lambda s: None
    return host


def test_remote_target_waits_for_a_mediator_that_is_still_busy(api, monkeypatch):
    busy = {"found": True, "state": "busy", "busy_model": "m", "host": "10.0.0.5", "port": 8000}
    idle = dict(busy, state="idle")
    host = _host_with(api, [busy, busy, idle], monkeypatch)
    assert host.remote_target("translation") == {"mode": "remote", "host": "10.0.0.5", "port": 8000}


def test_remote_target_gives_up_if_the_mediator_stays_busy(api, monkeypatch):
    busy = {"found": True, "state": "loading", "busy_model": "m", "host": "10.0.0.5", "port": 8000}
    host = _host_with(api, [busy], monkeypatch)
    with pytest.raises(ValueError, match="ocupado"):
        host.remote_target("translation")


def test_approve_renames_without_a_waiting_run_returns_an_error(api):
    result = api.approve_pipeline_renames("nope", [])
    assert "error" in result and "esperando" in result["error"]


def test_host_reads_the_filenames_prompt_and_renames_with_the_tool(api, tmp_path, monkeypatch):
    from api import _PipelineHost
    from core.translation import prompts as translation_prompts

    seen = []
    monkeypatch.setattr(translation_prompts, "get_translation_prompt", lambda lang, kind: seen.append(kind) or "p")
    monkeypatch.setattr(translation_prompts, "get_glossary", lambda lang: "g")
    host = _PipelineHost(api)
    assert host.translation_assets("japanese", "filenames") == ("p", "g")
    assert seen == ["filenames"]
    old = tmp_path / "あ.mp3"
    old.write_text("x", encoding="utf-8")
    result = host.apply_renames([(str(old), "Track.mp3")])
    assert result["renamed"] == [{"old": str(old), "new": str(tmp_path / "Track.mp3")}]


def test_preview_and_run_accept_chosen_folders(api, tmp_path):
    base = tmp_path / "obra"
    noisy(base / "fotos" / "a.png")
    tpl = image_only_template()
    out = api.preview_pipeline(tpl, str(base), None, {"img": "fotos"})
    assert out["sources"]["img"]["folder"] == "fotos" and len(out["sources"]["img"]["files"]) == 1
    assert "error" in api.run_pipeline({"template": tpl, "base_folder": str(base), "folders": {"img": "../x"}})
