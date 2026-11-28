"""
Pipeline (core/pipeline): forma de la plantilla, fuentes, validación, vista previa y ejecución.

La ejecución se prueba con un host falso que imita la API pública de las tools: plan_X devuelve una
fila por entrada con la salida prevista; run_X escribe esas salidas y emite `done` con el job_id.
"""
import copy
import json
import threading
import time
from pathlib import Path

import pytest

from core.pipeline.defaults import asmr_template
from core.pipeline.model import parse_template, safe_relative_folder
from core.pipeline.registry import REMOTE_TOOLS, TOOL_PORTS, TOOLS, Artifact, Context, PlanItem
from core.pipeline.runner import (
    BLOCKED, CANCELLED, FAILED, OK, PARTIAL, SKIPPED, WARNING,
    ITEM_EXISTED, ITEM_FAILED, ITEM_OK, PipelineRunner,
)
from core.pipeline.sources import apply_override, resolve_source
from core.pipeline.store import PipelineStore
from core.pipeline.validate import preview, static_issues

SRT = "1\n00:00:00,000 --> 00:00:01,000\nhola\n"


def parse(raw):
    return parse_template(raw, TOOL_PORTS, REMOTE_TOOLS)


def touch(path: Path, content="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def fixed_image_template():
    """
    La variante con imagen FIJA (la plantilla de referencia anterior): fuente de una sola imagen →
    Optimizar imagen → Audio→Video. Los tests del runner la usan porque cubre más casos (entradas
    opcionales, pasos independientes, una rama que se puede omitir).
    """
    t = asmr_template()
    t["sources"][2] = {"id": "portada", "label": "Imagen de fondo", "kind": "image", "rule": "images"}
    a2v = t["steps"][2]
    a2v["inputs"] = {"audio": "source:final", "image": "step:imagen"}
    a2v["params"] = {"encoder": None, "fps": 1, "crf": 23, "preset": None, "resolution": "1280x720", "copy_audio": True}
    t["steps"].insert(2, {"id": "imagen", "tool": "optimize_image", "label": "", "target": "local",
                          "on_existing": "skip", "inputs": {"image": "source:portada"},
                          "params": {"max_kb": 200}, "ui": {}})
    return t


def asmr(model="m.gguf"):
    t = fixed_image_template()
    t["steps"][1]["params"]["model"] = model
    return t


def slideshow_asmr(model="m.gguf"):
    t = asmr_template()
    t["steps"][1]["params"]["model"] = model
    return t


def asmr_folder(tmp_path, stems=("01", "02"), split=True, image=True):
    for stem in stems:
        if split:
            touch(tmp_path / "audios" / "noSe" / f"{stem}.mp3")
            touch(tmp_path / "audios" / "se" / f"{stem}.mp3")
        else:
            touch(tmp_path / "audios" / f"{stem}.mp3")
    if image:
        touch(tmp_path / "images" / "cover.png", "x" * 500)
    return tmp_path


# ── Host falso ────────────────────────────────────────────────────────────────


def _out(tool, path, opts):
    p = Path(path)
    base = Path(opts.get("base_folder", p.parent))
    if tool == "optimize_image":
        return p.parent / f"{p.stem}_opt.jpg"
    if tool == "audio_to_video":
        return base / "videos" / f"{p.stem}.mp4"
    if tool == "transcribe":
        return base / "transcriptions" / (opts.get("output_subfolder") or "japanese") / f"{p.stem}.{opts.get('output_format', 'srt')}"
    if tool == "translate":
        return base / "transcriptions" / opts["output_subfolder"] / f"{p.stem}.srt"
    if tool == "embed_subtitles":
        return p  # escribe en el propio video
    raise AssertionError(tool)


# Lo que el FakeHost deja en un video al "incrustarle" la pista (has_subtitles lo reconoce).
EMBEDDED = "video con subtítulos"


class FakeHost:
    def __init__(self, durations=None):
        self.observers = []
        self.calls = []          # (tool, options) de cada run
        self.plans = []
        self.emitted = []
        self.alerts = 0
        self.fail_inputs: dict[str, set[str]] = {}  # tool -> stems que el run "no llega" a producir
        self.run_error: dict[str, str] = {}  # tool -> error del done
        self.hold = None                     # threading.Event: el run espera antes de emitir done
        self.cancelled = False
        self.remote = {"mode": "remote", "host": "h", "port": 1}

    # Inputs de cada tool en forma (input, salida)
    def _rows(self, tool, opts):
        if tool == "embed_subtitles":
            return [(p["video"], _out(tool, p["video"], opts)) for p in opts["pairs"]]
        return [(f, _out(tool, f, opts)) for f in opts["file_paths"]]

    def plan(self, tool, opts):
        self.plans.append((tool, copy.deepcopy(opts)))
        if not (opts.get("file_paths") or opts.get("pairs")):
            return {"error": "No hay nada que procesar."}
        files = []
        for i, (inp, out) in enumerate(self._rows(tool, opts)):
            row = {"index": i, "path": str(inp), "output": str(out), "exists": out.exists(), "duration": 10}
            if tool == "optimize_image":
                row["action"] = "reuse" if out.exists() else "optimize"
            files.append(row)
        return {"files": files}

    def run(self, tool, opts):
        self.calls.append((tool, copy.deepcopy(opts)))

        def work():
            if self.hold is not None:
                self.hold.wait(5)
            if self.cancelled:
                self._emit("audiotools:done", {"job_id": opts["job_id"], "success": False, "cancelled": True})
                return
            for inp, out in self._rows(tool, opts):
                if Path(inp).stem in self.fail_inputs.get(tool, set()):
                    continue
                touch(out, EMBEDDED if tool == "embed_subtitles" else SRT)
            error = self.run_error.get(tool)
            detail = {"job_id": opts["job_id"], "success": error is None, "cancelled": False}
            if error:
                detail["error"] = error
            self._emit("audiotools:done", detail)

        threading.Thread(target=work, daemon=True).start()

    def _emit(self, event, detail):
        for fn in list(self.observers):
            fn(event, detail)

    def cancel_tools(self):
        self.cancelled = True
        if self.hold is not None:
            self.hold.set()

    def observe(self, fn):
        self.observers.append(fn)
        return lambda: self.observers.remove(fn)

    def duration(self, path):
        return 10.0

    def has_subtitles(self, path):
        return Path(path).is_file() and Path(path).read_text(encoding="utf-8") == EMBEDDED

    def translation_assets(self, language):
        return (f"prompt-{language}", f"glossary-{language}")

    def best_encoder(self):
        return "nvidia"

    def remote_target(self, kind):
        if self.remote is None:
            raise ValueError("No se encontró el server mediador en la red.")
        return self.remote

    def emit(self, event, detail):
        self.emitted.append((event, copy.deepcopy(detail)))

    def alert(self):
        self.alerts += 1


def run_pipeline(tmp_path, template, host=None, run_params=None, overrides=None, store=None):
    host = host or FakeHost()
    store = store or PipelineStore(tmp_path / "_store")
    runner = PipelineRunner(host, store)
    runner.start(parse(template), str(tmp_path), run_params or {"raw_title": "T"}, overrides or {}, "run-1")
    runner._thread.join(10)
    assert not runner.running
    return runner.snapshot(), host, runner, store


def states(run):
    return {s["id"]: s["state"] for s in run["steps"]}


# ── Forma de la plantilla ─────────────────────────────────────────────────────


def test_the_reference_template_parses_and_round_trips():
    t = parse(asmr())
    assert parse(t.to_dict()).to_dict() == t.to_dict()
    assert [s.tool for s in t.steps] == ["transcribe", "translate", "optimize_image", "audio_to_video", "embed_subtitles"]


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda t: t.update(schema_version=2), "Versión de plantilla no soportada"),
        (lambda t: t.update(steps=[]), "no tiene pasos"),
        (lambda t: t.update(name=""), "falta «name»"),
        (lambda t: t.update(extra=1), "claves desconocidas"),
        (lambda t: t["steps"][0].update(tool="nope"), "la tool «nope» no existe"),
        (lambda t: t["steps"][0].update(id="Mal Id"), "no es válido"),
        (lambda t: t["steps"][1].update(id="transcribir"), "está repetido"),
        (lambda t: t["steps"][0]["inputs"].update(audio="source:nope"), "la fuente «nope» no existe"),
        (lambda t: t["steps"][0]["inputs"].update(otra="source:voz"), "la entrada «otra» no existe"),
        (lambda t: t["steps"][0]["inputs"].update(audio="step:traducir"), "no va antes"),
        (lambda t: t["steps"][0]["inputs"].update(audio="step:fantasma"), "el paso «fantasma» no existe"),
        (lambda t: t["steps"][0]["inputs"].update(audio="voz"), "no es válida"),
        (lambda t: t["steps"][2].update(target="remote"), "no se puede ejecutar en el mediador"),
        (lambda t: t["steps"][0].update(target="nube"), "«target»"),
        (lambda t: t["steps"][0].update(on_existing="nunca"), "on_existing"),
        (lambda t: t["sources"][0].update(kind="texto"), "el tipo «texto» no existe"),
        (lambda t: t["sources"][0].update(rule="images"), "no vale para el tipo «audio»"),
        (lambda t: t["sources"][0].update(rule="folder", folder="../fuera"), "relativa a la carpeta base"),
        (lambda t: t["steps"][0].update(ui={"x": "y" * 40000}), "demasiado grande"),
    ],
)
def test_invalid_templates_are_rejected_with_a_readable_message(mutate, message):
    t = asmr()
    mutate(t)
    with pytest.raises(ValueError, match=message):
        parse(t)


def test_remote_is_allowed_for_transcribe_and_translate():
    t = asmr()
    t["steps"][0]["target"] = "remote"
    t["steps"][1]["target"] = "remote"
    assert [s.target for s in parse(t).steps][:2] == ["remote", "remote"]


@pytest.mark.parametrize("raw, ok", [("audios/raw", "audios/raw"), ("a\\b\\", "a/b"), ("C:/x", None), ("/x", None), ("a/../b", None), ("", None)])
def test_safe_relative_folder(raw, ok):
    if ok is None:
        with pytest.raises(ValueError):
            safe_relative_folder(raw)
    else:
        assert safe_relative_folder(raw) == ok


# ── Fuentes ───────────────────────────────────────────────────────────────────


def _source(tmp_path, **raw):
    t = asmr()
    t["sources"] = [{"id": "s", "label": "S", **raw}]
    t["steps"] = [t["steps"][0]]
    t["steps"][0]["inputs"] = {"audio": "source:s"} if raw["kind"] == "audio" else {}
    return parse(t).sources[0]


def test_voice_and_final_prefer_their_subfolders(tmp_path):
    asmr_folder(tmp_path)
    touch(tmp_path / "audios" / "suelto.mp3")
    voice = resolve_source(_source(tmp_path, kind="audio", rule="voice"), tmp_path)
    final = resolve_source(_source(tmp_path, kind="audio", rule="final"), tmp_path)
    assert voice.folder == "audios/noSe" and [Path(a.path).name for a in voice.artifacts] == ["01.mp3", "02.mp3"]
    assert final.folder == "audios/se" and final.artifacts[0].path.endswith(str(Path("se/01.mp3")))
    assert voice.artifacts[0].key == final.artifacts[0].key == "01"


def test_without_subfolders_both_take_audios(tmp_path):
    asmr_folder(tmp_path, split=False)
    for rule in ("voice", "final"):
        r = resolve_source(_source(tmp_path, kind="audio", rule=rule), tmp_path)
        assert r.folder == "audios" and len(r.artifacts) == 2 and r.error is None


def test_an_empty_subfolder_falls_back_to_audios(tmp_path):
    asmr_folder(tmp_path, split=False)
    (tmp_path / "audios" / "noSe").mkdir()
    r = resolve_source(_source(tmp_path, kind="audio", rule="voice"), tmp_path)
    assert r.folder == "audios" and len(r.artifacts) == 2


def test_images_takes_the_lightest_non_opt_image_only(tmp_path):
    touch(tmp_path / "images" / "big.png", "x" * 900)
    touch(tmp_path / "images" / "small.jpg", "x" * 100)
    touch(tmp_path / "images" / "small_opt.jpg", "x")
    r = resolve_source(_source(tmp_path, kind="image", rule="images"), tmp_path)
    assert [Path(a.path).name for a in r.artifacts] == ["small.jpg"]


def test_folder_rule_filters_by_kind_and_reports_empty(tmp_path):
    touch(tmp_path / "transcriptions" / "japanese" / "a.srt", SRT)
    touch(tmp_path / "transcriptions" / "japanese" / "a.txt")
    r = resolve_source(_source(tmp_path, kind="subtitle", rule="folder", folder="transcriptions/japanese"), tmp_path)
    assert [Path(a.path).name for a in r.artifacts] == ["a.srt"] and r.artifacts[0].attrs == {"format": "srt"}
    empty = resolve_source(_source(tmp_path, kind="audio", rule="folder", folder="nada"), tmp_path)
    assert empty.artifacts == [] and empty.error == "No hay archivos en ./nada"


def test_override_is_a_subset_of_what_the_rule_found(tmp_path):
    asmr_folder(tmp_path)
    r = resolve_source(_source(tmp_path, kind="audio", rule="voice"), tmp_path)
    first = r.artifacts[0].path
    assert [a.path for a in apply_override(r, [first]).artifacts] == [first]
    assert apply_override(r, []).error
    with pytest.raises(ValueError, match="no pertenece"):
        apply_override(r, [str(tmp_path / "otro.mp3")])


# ── Validación estática ───────────────────────────────────────────────────────


def errors(issues):
    return [i["message"] for i in issues if i["level"] == "error"]


def test_the_reference_template_is_valid_once_a_model_is_chosen():
    assert errors(static_issues(parse(asmr()))) == []
    assert errors(static_issues(parse(asmr(model="")))) == ["«Translate (.srt)»: Elige un modelo de traducción."]


def test_a_kind_mismatch_is_an_error():
    t = asmr()
    t["steps"][1]["inputs"]["subtitle"] = "source:voz"
    assert any("espera subtitle y la conexión entrega audio" in m for m in errors(static_issues(parse(t))))


def test_transcribing_to_txt_cannot_feed_translate():
    t = asmr()
    t["steps"][0]["params"]["output_format"] = "txt"
    assert any("solo acepta .srt" in m for m in errors(static_issues(parse(t))))


def test_a_missing_required_input_is_an_error_and_an_optional_one_is_not():
    t = asmr()
    del t["steps"][3]["inputs"]["image"]
    assert errors(static_issues(parse(t))) == []
    del t["steps"][3]["inputs"]["audio"]
    assert any("falta conectar «Audios»" in m for m in errors(static_issues(parse(t))))


def test_invalid_params_are_caught_with_the_tool_own_validation():
    t = asmr()
    t["steps"][3]["params"]["crf"] = 99
    t["steps"][0]["params"]["beam_size"] = "x"
    msgs = errors(static_issues(parse(t)))
    assert any("crf" in m for m in msgs) and any("Transcribe" in m for m in msgs)


def test_two_steps_writing_the_same_folder_is_an_error():
    t = asmr()
    t["steps"][1]["params"]["output_subfolder"] = "Japanese"  # = la de transcribir (ja → japanese)
    assert any("escriben en la misma carpeta" in m for m in errors(static_issues(parse(t))))


def test_an_unused_source_and_a_multi_image_source_are_warnings():
    t = asmr()
    t["sources"].append({"id": "extra", "label": "Extra", "kind": "audio", "rule": "all"})
    t["sources"][2] = {"id": "portada", "label": "Imágenes", "kind": "image", "rule": "folder", "folder": "images"}
    warnings = [i["message"] for i in static_issues(parse(t)) if i["level"] == "warning"]
    assert any("«Extra» no la usa ningún paso" in w for w in warnings)
    assert any("acepta un solo archivo" in w for w in warnings)


# ── Vista previa ──────────────────────────────────────────────────────────────


def test_preview_follows_keys_and_reports_unpaired_files(tmp_path):
    asmr_folder(tmp_path, stems=("01", "02"))
    touch(tmp_path / "audios" / "se" / "03.mp3")  # tiene SFX pero no voz: no tendrá subtítulos
    p = preview(parse(asmr()), str(tmp_path))
    assert p["sources"]["final"]["folder"] == "audios/se"
    assert p["steps"]["video"]["outputs"] == 3
    assert p["steps"]["subtitulos"]["outputs"] == 2
    assert p["steps"]["subtitulos"]["unmatched"] == ["03"]
    assert errors(p["issues"]) == []
    assert any("sin pareja" in i["message"] for i in p["issues"] if i["level"] == "warning")


def test_preview_without_images_skips_the_optional_branch(tmp_path):
    asmr_folder(tmp_path, image=False)
    p = preview(parse(asmr()), str(tmp_path))
    assert errors(p["issues"]) == []
    assert any("se omitirá (su salida es opcional)" in i["message"] for i in p["issues"])


def test_preview_without_audio_is_an_error_only_at_the_first_step(tmp_path):
    p = preview(parse(asmr()), str(tmp_path))
    msgs = errors(p["issues"])
    assert msgs == ["«Transcribe»: «Audios» no recibe ningún archivo.", "«Audio → Video»: «Audios» no recibe ningún archivo."]


def test_preview_plans_source_only_steps_with_the_host_and_counts_skips(tmp_path):
    asmr_folder(tmp_path)
    touch(tmp_path / "transcriptions" / "japanese" / "01.srt", SRT)
    host = FakeHost()
    p = preview(parse(asmr()), str(tmp_path), host=host)
    assert p["steps"]["transcribir"]["will_skip"] == 1
    # Audio→Video depende de Optimizar imagen (un paso): su plan se pide recién al ejecutar.
    assert [tool for tool, _ in host.plans] == ["transcribe", "optimize_image"]


def test_preview_reports_a_plan_error_and_a_missing_base(tmp_path):
    asmr_folder(tmp_path)

    class Broken(FakeHost):
        def plan(self, tool, opts):
            return {"error": "ruta demasiado larga"}

    assert "«Transcribe»: ruta demasiado larga" in errors(preview(parse(asmr()), str(tmp_path), host=Broken())["issues"])
    assert "La carpeta base no existe" in errors(preview(parse(asmr()), str(tmp_path / "x"))["issues"])[-1]


# ── Ejecución ─────────────────────────────────────────────────────────────────


def test_the_asmr_pipeline_runs_every_step_in_order_with_the_right_options(tmp_path):
    asmr_folder(tmp_path)
    run, host, _, _ = run_pipeline(tmp_path, asmr())

    assert run["state"] == OK, run
    assert all(s == OK for s in states(run).values())
    assert [t for t, _ in host.calls] == ["transcribe", "translate", "optimize_image", "audio_to_video", "embed_subtitles"]
    opts = dict(host.calls)
    assert [Path(p).parent.name for p in opts["transcribe"]["file_paths"]] == ["noSe", "noSe"]
    assert opts["transcribe"]["target"] == {"mode": "local"}
    assert opts["translate"]["raw_title"] == "T"
    assert (opts["translate"]["base_prompt"], opts["translate"]["glossary"]) == ("prompt-japanese", "glossary-japanese")
    assert opts["audio_to_video"]["encoder"] == "nvidia" and "preset" not in opts["audio_to_video"]
    assert opts["audio_to_video"]["background_image"].endswith("cover_opt.jpg")
    assert [Path(p).parent.name for p in opts["audio_to_video"]["file_paths"]] == ["se", "se"]
    # La key une el .srt traducido (de noSe/01) con el video hecho de se/01.
    pairs = opts["embed_subtitles"]["pairs"]
    assert [(Path(p["video"]).name, Path(p["subtitle"]).parent.name) for p in pairs] == [("01.mp4", "english"), ("02.mp4", "english")]
    assert all(c[1]["job_id"].startswith("pl-") for c in host.calls)
    # Los subtítulos van en el propio video: ni copia ni carpeta aparte.
    assert host.has_subtitles(tmp_path / "videos" / "01.mp4")
    assert not (tmp_path / "videos" / "subtitled").exists()


def test_every_change_is_published_and_saved(tmp_path):
    asmr_folder(tmp_path)
    run, host, _, store = run_pipeline(tmp_path, asmr())
    runs = [d for e, d in host.emitted if e == "audiotools:pipeline:run"]
    assert len(runs) > 5 and runs[-1]["run"]["state"] == OK
    assert store.get_run("run-1")["state"] == OK
    assert json.dumps(run)


def test_existing_complete_outputs_are_skipped_and_still_flow_downstream(tmp_path):
    asmr_folder(tmp_path)
    touch(tmp_path / "transcriptions" / "japanese" / "01.srt", SRT)
    touch(tmp_path / "transcriptions" / "japanese" / "02.srt", SRT)
    run, host, _, _ = run_pipeline(tmp_path, asmr())
    assert states(run)["transcribir"] == SKIPPED
    assert "transcribe" not in [t for t, _ in host.calls]
    assert [i["state"] for i in run["steps"][0]["items"]] == [ITEM_EXISTED, ITEM_EXISTED]
    assert len(dict(host.calls)["translate"]["file_paths"]) == 2


def test_only_the_missing_outputs_are_sent_to_the_tool(tmp_path):
    asmr_folder(tmp_path)
    touch(tmp_path / "transcriptions" / "japanese" / "01.srt", SRT)
    run, host, _, _ = run_pipeline(tmp_path, asmr())
    assert [Path(p).stem for p in dict(host.calls)["transcribe"]["file_paths"]] == ["02"]
    assert sorted(i["state"] for i in run["steps"][0]["items"]) == [ITEM_EXISTED, ITEM_OK]
    assert len(run["steps"][0]["outputs"]) == 2


def test_an_incomplete_existing_output_is_redone(tmp_path):
    asmr_folder(tmp_path)
    touch(tmp_path / "transcriptions" / "japanese" / "01.srt", "a medias")  # sin '-->'
    _, host, _, _ = run_pipeline(tmp_path, asmr())
    assert len(dict(host.calls)["transcribe"]["file_paths"]) == 2


def test_overwrite_ignores_existing_outputs(tmp_path):
    asmr_folder(tmp_path)
    touch(tmp_path / "transcriptions" / "japanese" / "01.srt", SRT)
    t = asmr()
    t["steps"][0]["on_existing"] = "overwrite"
    _, host, _, _ = run_pipeline(tmp_path, t)
    assert len(dict(host.calls)["transcribe"]["file_paths"]) == 2


def test_a_failed_step_blocks_its_dependents_but_not_the_independent_ones(tmp_path):
    asmr_folder(tmp_path)
    host = FakeHost()
    host.fail_inputs = {"transcribe": {"01", "02"}}
    host.run_error["transcribe"] = "CUDA out of memory"
    run, host, _, _ = run_pipeline(tmp_path, asmr(), host)
    s = states(run)
    assert (s["transcribir"], s["traducir"], s["subtitulos"]) == (FAILED, BLOCKED, BLOCKED)
    assert (s["imagen"], s["video"]) == (OK, OK)
    assert run["state"] == FAILED
    assert run["steps"][0]["message"] == "CUDA out of memory"
    alerts = [d for e, d in host.emitted if e == "audiotools:pipeline:alert"]
    assert alerts[0]["step_id"] == "transcribir" and alerts[0]["message"] == "CUDA out of memory"
    assert host.alerts >= 1


def test_a_failed_optional_input_blocks_instead_of_running_without_it(tmp_path):
    # Si Optimizar imagen falla, el video NO debe salir en silencio con fondo negro.
    asmr_folder(tmp_path)
    host = FakeHost()
    host.fail_inputs = {"optimize_image": {"cover"}}
    host.run_error["optimize_image"] = "imagen dañada"
    run, host, _, _ = run_pipeline(tmp_path, asmr(), host)
    assert (states(run)["imagen"], states(run)["video"]) == (FAILED, BLOCKED)
    assert "audio_to_video" not in [t for t, _ in host.calls]


def test_a_partial_step_passes_only_its_good_outputs_and_alerts(tmp_path):
    asmr_folder(tmp_path)
    host = FakeHost()
    host.fail_inputs = {"transcribe": {"02"}}
    run, host, _, _ = run_pipeline(tmp_path, asmr(), host)
    assert states(run)["transcribir"] == PARTIAL
    assert [i["state"] for i in run["steps"][0]["items"]] == [ITEM_OK, ITEM_FAILED]
    assert [Path(p).stem for p in dict(host.calls)["translate"]["file_paths"]] == ["01"]
    assert run["state"] == PARTIAL
    assert any(e == "audiotools:pipeline:alert" for e, _ in host.emitted)


def test_done_with_a_warning_marks_the_step(tmp_path):
    asmr_folder(tmp_path)

    class Warn(FakeHost):
        def _emit(self, event, detail):
            if event == "audiotools:done" and detail.get("success"):
                detail = {**detail, "warning": "ojo"}
            super()._emit(event, detail)

    run, _, _, _ = run_pipeline(tmp_path, asmr(), Warn())
    assert all(s == WARNING for s in states(run).values()) and run["state"] == WARNING


def test_without_images_the_video_goes_with_black_background(tmp_path):
    asmr_folder(tmp_path, image=False)
    run, host, _, _ = run_pipeline(tmp_path, asmr())
    assert states(run)["imagen"] == SKIPPED and run["state"] == OK
    assert dict(host.calls)["audio_to_video"]["background_image"] is None


def test_a_plan_error_fails_the_step(tmp_path):
    asmr_folder(tmp_path)

    class PlanFails(FakeHost):
        def plan(self, tool, opts):
            return {"error": "carpeta inválida"} if tool == "translate" else super().plan(tool, opts)

    run, host, _, _ = run_pipeline(tmp_path, asmr(), PlanFails())
    assert states(run)["traducir"] == FAILED and run["steps"][1]["message"] == "carpeta inválida"
    assert "translate" not in [t for t, _ in host.calls]


def test_remote_steps_resolve_the_mediator_or_fail_clearly(tmp_path):
    asmr_folder(tmp_path)
    t = asmr()
    t["steps"][0]["target"] = "remote"
    run, host, _, _ = run_pipeline(tmp_path, t)
    assert dict(host.calls)["transcribe"]["target"] == {"mode": "remote", "host": "h", "port": 1}

    host = FakeHost()
    host.remote = None
    run, _, _, _ = run_pipeline(tmp_path, t, host)
    assert states(run)["transcribir"] == FAILED and "mediador" in run["steps"][0]["message"]


def test_cancel_stops_the_current_step_and_the_rest(tmp_path):
    asmr_folder(tmp_path)
    host = FakeHost()
    host.hold = threading.Event()
    runner = PipelineRunner(host, PipelineStore(tmp_path / "_s"))
    runner.start(parse(asmr()), str(tmp_path), {}, {}, "run-c")
    for _ in range(100):
        if host.calls:
            break
        time.sleep(0.02)
    runner.cancel()
    runner._thread.join(10)
    run = runner.snapshot()
    assert run["state"] == CANCELLED
    assert states(run)["transcribir"] == CANCELLED
    assert all(s == CANCELLED for sid, s in states(run).items() if sid != "transcribir")
    assert [t for t, _ in host.calls] == ["transcribe"]


def test_resume_reruns_only_what_did_not_finish(tmp_path):
    asmr_folder(tmp_path)
    host = FakeHost()
    host.run_error["translate"] = "modelo no cargó"
    host.fail_inputs = {"translate": {"01", "02"}}
    run, host, runner, store = run_pipeline(tmp_path, asmr(), host)
    assert states(run)["traducir"] == FAILED

    fixed = FakeHost()
    runner2 = PipelineRunner(fixed, store)
    runner2.resume(store.get_run("run-1"))
    runner2._thread.join(10)
    run2 = runner2.snapshot()
    assert run2["state"] == OK
    # transcribir, imagen y video ya estaban: solo se rehacen traducir y subtitulos.
    assert [t for t, _ in fixed.calls] == ["translate", "embed_subtitles"]
    # Cada intento lleva otro job_id: un `done` rezagado del intento anterior no se confunde.
    assert run2["steps"][1]["attempt"] == 2
    assert run2["steps"][1]["job_id"].endswith("-traducir-2")


def test_only_one_pipeline_at_a_time(tmp_path):
    asmr_folder(tmp_path)
    host = FakeHost()
    host.hold = threading.Event()
    runner = PipelineRunner(host, PipelineStore(tmp_path / "_s"))
    runner.start(parse(asmr()), str(tmp_path), {}, {}, "r1")
    with pytest.raises(ValueError, match="Ya hay un pipeline"):
        runner.start(parse(asmr()), str(tmp_path), {}, {}, "r2")
    host.hold.set()
    runner._thread.join(10)


def test_a_step_that_raises_fails_without_hanging_the_pipeline(tmp_path):
    asmr_folder(tmp_path)

    class Boom(FakeHost):
        def best_encoder(self):
            raise RuntimeError("probe roto")

    run, _, _, _ = run_pipeline(tmp_path, asmr(), Boom())
    assert states(run)["video"] == FAILED and "probe roto" in run["steps"][3]["message"]
    assert states(run)["subtitulos"] == BLOCKED


def test_source_overrides_limit_the_files(tmp_path):
    asmr_folder(tmp_path)
    keep = str(tmp_path / "audios" / "noSe" / "01.mp3")
    run, host, _, _ = run_pipeline(tmp_path, asmr(), overrides={"voz": [keep]})
    assert dict(host.calls)["transcribe"]["file_paths"] == [keep]
    # El 02 tiene video pero no subtítulo: Incrustar solo recibe el par 01.
    assert [Path(p["video"]).stem for p in dict(host.calls)["embed_subtitles"]["pairs"]] == ["01"]


# ── Registro ──────────────────────────────────────────────────────────────────


def test_every_descriptor_points_to_existing_api_methods():
    from api import AudioToolsAPI

    for desc in TOOLS.values():
        # Traducir nombres no tiene plan: el runner lo maneja aparte (runner._run_rename).
        if desc.id != "translate_filenames":
            assert callable(getattr(AudioToolsAPI, desc.plan_method))
        assert callable(getattr(AudioToolsAPI, desc.run_method))


def test_embed_build_pairs_by_key_and_drops_the_unpaired():
    desc = TOOLS["embed_subtitles"]
    inputs = {
        "video": [Artifact("v/01.mp4", "video", "01"), Artifact("v/02.mp4", "video", "02")],
        "subtitle": [Artifact("s/01 (no SE).srt", "subtitle", "01")],
    }
    opts = desc.build(inputs, {"language": "spa"}, Context("C:/b"))
    assert opts["pairs"] == [{"video": "v/01.mp4", "subtitle": "s/01 (no SE).srt"}]
    assert opts["language"] == "spa"


def test_a2v_rejects_several_background_images():
    desc = TOOLS["audio_to_video"]
    inputs = {"audio": [Artifact("a.mp3", "audio", "a")], "image": [Artifact("1.png", "image", "1"), Artifact("2.png", "image", "2")]}
    with pytest.raises(ValueError, match="una sola"):
        desc.build(inputs, {"encoder": "cpu"}, Context("C:/b"))


def test_video_completeness_checks_the_duration(tmp_path):
    out = touch(tmp_path / "v.mp4")
    item = PlanItem("a.mp3", str(out), {"duration": 100})

    class H:
        def __init__(self, d):
            self.d = d

        def duration(self, p):
            return self.d

    check = TOOLS["audio_to_video"].is_complete
    assert check(item, H(99.0)) and check(item, H(101.5))
    assert not check(item, H(40.0))
    assert not check(PlanItem("a.mp3", str(tmp_path / "nope.mp4"), {"duration": 100}), H(100))


def test_embedding_in_place_only_redoes_the_videos_without_a_track(tmp_path):
    asmr_folder(tmp_path)
    run_pipeline(tmp_path, asmr())
    # Se rehace el video 02 (queda sin pista): solo ese vuelve a pasar por Incrustar.
    touch(tmp_path / "videos" / "02.mp4", "video nuevo, sin pista")
    run, host, _, _ = run_pipeline(tmp_path, asmr(), store=PipelineStore(tmp_path / "_store2"))
    assert run["state"] == OK
    assert [Path(p["video"]).name for p in dict(host.calls)["embed_subtitles"]["pairs"]] == ["02.mp4"]
    assert host.has_subtitles(tmp_path / "videos" / "02.mp4")


def test_a_second_run_with_every_video_subtitled_skips_the_embedding(tmp_path):
    asmr_folder(tmp_path)
    run_pipeline(tmp_path, asmr())
    run, host, _, _ = run_pipeline(tmp_path, asmr(), store=PipelineStore(tmp_path / "_store2"))
    assert states(run)["subtitulos"] == SKIPPED
    assert "embed_subtitles" not in [t for t, _ in host.calls]


def test_a_saved_template_with_the_old_output_subfolder_still_runs(tmp_path):
    asmr_folder(tmp_path)
    t = asmr()
    embed = next(s for s in t["steps"] if s["tool"] == "embed_subtitles")
    embed["params"]["output_subfolder"] = "subtitled"
    assert errors(static_issues(parse(t))) == []
    run, host, _, _ = run_pipeline(tmp_path, t)
    assert run["state"] == OK
    assert "output_subfolder" not in dict(host.calls)["embed_subtitles"]


def test_embed_completeness_checks_for_a_subtitle_track(tmp_path):
    out = touch(tmp_path / "v.mp4")
    item = PlanItem(str(out), str(out), {"duration": 100})

    class H:
        def __init__(self, has):
            self.has = has

        def has_subtitles(self, p):
            if isinstance(self.has, Exception):
                raise self.has
            return self.has

    check = TOOLS["embed_subtitles"].is_complete
    assert check(item, H(True))
    assert not check(item, H(False))
    assert not check(item, H(RuntimeError("ffprobe roto")))
    assert not check(item, None)
    assert not check(PlanItem("x", str(tmp_path / "nope.mp4"), {}), H(True))


# ── Store ─────────────────────────────────────────────────────────────────────


def test_store_templates_and_runs(tmp_path):
    store = PipelineStore(tmp_path)
    assert store.list_templates() == [] and store.list_runs() == []
    store.save_template(asmr())
    assert [t["id"] for t in store.list_templates()] == ["asmr"]
    assert store.get_template("asmr")["name"].startswith("ASMR")
    assert store.delete_template("asmr") and not store.delete_template("asmr")
    with pytest.raises(ValueError):
        store.get_template("../x")
    for i in range(35):
        store.save_run({"run_id": f"r{i:03d}", "template": {"name": "n"}, "state": "ok"})
    runs = store.list_runs()
    assert len(runs) == 30 and runs[0]["run_id"] == "r034"


# ── Plantilla de referencia: slideshow ────────────────────────────────────────


def test_the_reference_template_uses_a_slideshow_of_all_images():
    t = parse(slideshow_asmr())
    assert [s.tool for s in t.steps] == ["transcribe", "translate", "audio_to_video", "embed_subtitles"]
    assert t.source("imagenes").rule == "all"
    assert errors(static_issues(t)) == []
    # Sin un modelo, el único error es ese.
    assert errors(static_issues(parse(slideshow_asmr(model="")))) == ["«Translate (.srt)»: Elige un modelo de traducción."]


def test_the_all_images_rule_takes_every_original(tmp_path):
    touch(tmp_path / "images" / "b.png")
    touch(tmp_path / "images" / "a.jpg")
    touch(tmp_path / "images" / "a_opt.jpg")
    src = parse(slideshow_asmr()).source("imagenes")
    assert [Path(a.path).name for a in resolve_source(src, tmp_path).artifacts] == ["a.jpg", "b.png"]


def test_the_slideshow_gets_every_image_in_order(tmp_path):
    asmr_folder(tmp_path, image=False)
    for name in ("02.png", "01.jpg", "03.webp"):
        touch(tmp_path / "images" / name)
    run, host, _, _ = run_pipeline(tmp_path, slideshow_asmr())
    assert run["state"] == OK, run
    opts = dict(host.calls)["audio_to_video"]
    assert [Path(p).name for p in opts["background_images"]] == ["01.jpg", "02.png", "03.webp"]
    assert opts["background_image"] is None and opts["background_mode"] == "slideshow"
    assert (opts["fps"], opts["resolution"], opts["slide_seconds"]) == (30, "1920x1080", 20.0)


def test_a_slideshow_without_images_is_an_error_in_the_preview(tmp_path):
    asmr_folder(tmp_path, image=False)
    p = preview(parse(slideshow_asmr()), str(tmp_path))
    assert "«Audio → Video»: «Imagen de fondo» no recibe ningún archivo." in errors(p["issues"])


def test_a_slideshow_needs_its_images_connected_and_accepts_many():
    t = slideshow_asmr()
    t["sources"][2]["rule"] = "folder"
    t["sources"][2]["folder"] = "images"
    assert not [i for i in static_issues(parse(t)) if "acepta un solo archivo" in i["message"]]
    del t["steps"][2]["inputs"]["image"]
    assert any("falta conectar «Imagen de fondo»" in m for m in errors(static_issues(parse(t))))


def test_a_fixed_image_step_still_rejects_several_images():
    desc = TOOLS["audio_to_video"]
    inputs = {"audio": [Artifact("a.mp3", "audio", "a")],
              "image": [Artifact("1.png", "image", "1"), Artifact("2.png", "image", "2")]}
    with pytest.raises(ValueError, match="slideshow"):
        desc.build(inputs, {"encoder": "cpu"}, Context("C:/b"))
    opts = desc.build(inputs, {"encoder": "cpu", "background_mode": "slideshow"}, Context("C:/b"))
    assert opts["background_images"] == ["1.png", "2.png"]


def test_a_bad_source_folder_names_the_source():
    t = asmr()
    t["sources"].append({"id": "subs", "label": "Subtítulos", "kind": "subtitle", "rule": "folder", "folder": ""})
    with pytest.raises(ValueError, match=r"^Fuente 4 \(«Subtítulos»\): La carpeta de la fuente no puede estar vacía"):
        parse(t)
