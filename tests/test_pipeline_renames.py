"""
Pipeline: el paso «Traducir nombres» (core/pipeline/renames.py + runner._run_rename).

Va primero, traduce los nombres de los archivos de las fuentes (una vez por nombre: se/ y noSe/
comparten nombre), los renombra en su lugar y los pasos siguientes ya reciben las rutas nuevas.
El host falso traduce con un diccionario y renombra con la misma apply_renames de la tool.
"""
import threading
import time
from pathlib import Path

import pytest

from core.pipeline import renames
from core.pipeline.defaults import asmr_template
from core.pipeline.runner import AWAITING, BLOCKED, CANCELLED, FAILED, OK, PARTIAL, SKIPPED, WARNING, PipelineRunner
from core.pipeline.store import PipelineStore
from core.pipeline.validate import preview, static_issues
from core.translation.filenames_runner import FilenameTranslateRunner
from tests.test_pipeline import FakeHost, parse, touch

JP1, JP2 = "トラック一", "トラック二"


def detect(text):
    return "ja" if any(ord(c) > 127 for c in text) else "en"


class RenameHost(FakeHost):
    def __init__(self, translations=None):
        super().__init__()
        self.translations = translations if translations is not None else {JP1: "Track One", JP2: "Track Two"}
        self.apply_error = None   # ruta (stem) cuyo renombre "falla"

    def detect_language(self, text):
        return detect(text)

    def translation_assets(self, language, kind="srt"):
        return (f"prompt-{language}-{kind}", f"glossary-{language}")

    def apply_renames(self, pairs):
        ok = [(old, new) for old, new in pairs if Path(old).stem != self.apply_error]
        result = FilenameTranslateRunner().apply_renames(ok)
        for old, new in pairs:
            if Path(old).stem == self.apply_error:
                result["errors"].append({"path": old, "error": "en uso"})
        return result

    def run(self, tool, opts):
        if tool != "translate_filenames":
            return super().run(tool, opts)
        self.calls.append((tool, opts))

        def work():
            if self.hold is not None:
                self.hold.wait(5)
            if self.cancelled:
                self._emit("audiotools:done", {"job_id": opts["job_id"], "success": False, "cancelled": True})
                return
            error = self.run_error.get(tool)
            if error:
                self._emit("audiotools:done", {"job_id": opts["job_id"], "success": False, "error": error})
                return
            files = []
            for f in opts["files"]:
                p = Path(f["name"])
                files.append({**f, "translated_name": self.translations.get(p.stem, p.stem) + p.suffix})
            self._emit("audiotools:translation:preview_ready", {"job_id": opts["job_id"], "files": files})
            self._emit("audiotools:done", {"job_id": opts["job_id"], "success": True, "cancelled": False})

        threading.Thread(target=work, daemon=True).start()


def rename_step(confirm=False, model="m.gguf"):
    return {"id": "nombres", "tool": "translate_filenames", "label": "", "target": "local", "on_existing": "skip",
            "inputs": {}, "params": {"source_language": "japanese", "model": model, "n_gpu_layers": 20,
                                     "n_ctx": 4096, "temperature": 0.3, "confirm": confirm}, "ui": {}}


def template(confirm=False, model="m.gguf"):
    t = asmr_template()
    t["steps"][1]["params"]["model"] = "m.gguf"
    t["steps"].insert(0, rename_step(confirm, model))
    return t


def folder(tmp_path, stems=(JP1, JP2)):
    for stem in stems:
        touch(tmp_path / "audios" / "noSe" / f"{stem}.mp3")
        touch(tmp_path / "audios" / "se" / f"{stem}.mp3")
    touch(tmp_path / "images" / "cover.png", "x" * 500)
    return tmp_path


def start(tmp_path, tpl, host):
    runner = PipelineRunner(host, PipelineStore(tmp_path / "_store"))
    runner.start(parse(tpl), str(tmp_path), {"raw_title": "T", "raw_publisher_info": "P"}, {}, "run-1")
    return runner


def finish(runner):
    runner._thread.join(10)
    assert not runner.running
    return runner.snapshot()


def wait_state(runner, index, state):
    for _ in range(200):
        snap = runner.snapshot()
        if snap["steps"][index]["state"] == state:
            return snap
        time.sleep(0.02)
    pytest.fail(f"el paso {index} no llegó a {state}")


def names(path: Path):
    return sorted(p.name for p in path.iterdir())


# ── Lógica pura ───────────────────────────────────────────────────────────────


def test_groups_join_files_with_the_same_name_across_folders():
    gs = renames.groups(["C:/b/se/A.mp3", "C:/b/noSe/a.mp3", "C:/b/noSe/B.mp3"])
    assert [(g["key"], len(g["paths"])) for g in gs] == [("a", 2), ("b", 1)]


def test_only_names_that_are_not_english_are_sent_to_the_model():
    gs = renames.groups(["C:/b/x/" + JP1 + ".mp3", "C:/b/x/cover.png"])
    entries = renames.translation_entries(gs, detect)
    assert [e["name"] for e in entries] == [JP1 + ".mp3"]
    assert entries[0]["needs_translation"] is True and entries[0]["is_dir"] is False


def test_proposals_flag_names_that_would_collide(tmp_path):
    a, b, c = (touch(tmp_path / f"{s}.mp3") for s in ("あ", "い", "う"))
    touch(tmp_path / "Taken.mp3")
    gs = renames.groups([str(a), str(b), str(c)])
    rows = {r["old"]: r for r in renames.proposals(gs, {"あ": "Same", "い": "same", "う": "Taken"})}
    assert "también" in rows["あ"]["conflict"] and "también" in rows["い"]["conflict"]
    assert "Ya existe" in rows["う"]["conflict"]


def test_a_name_that_only_changes_case_is_not_a_conflict(tmp_path):
    a = touch(tmp_path / "track.mp3")
    rows = renames.proposals(renames.groups([str(a)]), {"track": "Track"})
    assert rows == [{"key": "track", "old": "track", "new": "Track", "is_dir": False, "files": ["track.mp3"], "conflict": None}]


def test_the_new_name_of_one_file_cannot_be_the_name_of_another_source_file(tmp_path):
    a, b = touch(tmp_path / "se" / "あ.mp3"), touch(tmp_path / "noSe" / "Track.mp3")
    rows = renames.proposals(renames.groups([str(a), str(b)]), {"あ": "track"})
    assert "Ya hay otro archivo" in rows[0]["conflict"]


def test_remap_sources_changes_paths_and_keys():
    sources = {"voz": {"folder": "audios", "artifacts": [{"path": "C:/b/あ.mp3", "kind": "audio", "key": "あ", "attrs": {}}]}}
    out = renames.remap_sources(sources, {"c:/b/あ.mp3": "C:/b/Track.mp3"})
    assert out["voz"]["artifacts"][0]["path"] == "C:/b/Track.mp3"
    assert out["voz"]["artifacts"][0]["key"] == "track"
    assert sources["voz"]["artifacts"][0]["path"] == "C:/b/あ.mp3"  # no toca el original


# ── Ejecución ─────────────────────────────────────────────────────────────────


def test_renames_first_and_the_next_steps_use_the_new_names(tmp_path):
    folder(tmp_path)
    host = RenameHost()
    snap = finish(start(tmp_path, template(), host))

    assert snap["state"] == OK
    assert names(tmp_path / "audios" / "se") == ["Track One.mp3", "Track Two.mp3"]
    assert names(tmp_path / "audios" / "noSe") == ["Track One.mp3", "Track Two.mp3"]
    tool, opts = host.calls[0]
    assert tool == "translate_filenames"
    assert [f["name"] for f in opts["files"]] == [JP1 + ".mp3", JP2 + ".mp3"]  # una vez por nombre
    assert opts["base_prompt"] == "prompt-japanese-filenames"
    assert opts["raw_publisher_info"] == "P"
    transcribe = next(o for t, o in host.calls if t == "transcribe")
    assert [Path(p).name for p in transcribe["file_paths"]] == ["Track One.mp3", "Track Two.mp3"]
    embed = next(o for t, o in host.calls if t == "embed_subtitles")
    assert len(embed["pairs"]) == 2  # se y noSe siguen emparejados por key
    step = snap["steps"][0]
    assert step["state"] == OK and "4 archivo(s) renombrado(s)" in step["message"]
    assert {it["key"] for it in step["items"] if it["state"] == "ok"} == {"track one", "track two"}


def test_names_already_in_english_skip_the_model(tmp_path):
    folder(tmp_path, stems=("01", "02"))
    host = RenameHost()
    snap = finish(start(tmp_path, template(), host))
    assert snap["steps"][0]["state"] == SKIPPED
    assert all(t != "translate_filenames" for t, _ in host.calls)
    assert snap["state"] == OK


def test_if_the_translation_fails_nothing_else_runs(tmp_path):
    folder(tmp_path)
    host = RenameHost()
    host.run_error["translate_filenames"] = "no hay modelo"
    snap = finish(start(tmp_path, template(), host))
    assert snap["steps"][0]["state"] == FAILED
    assert [s["state"] for s in snap["steps"][1:]] == [BLOCKED] * 4
    assert [t for t, _ in host.calls] == ["translate_filenames"]
    assert names(tmp_path / "audios" / "se") == sorted([JP1 + ".mp3", JP2 + ".mp3"])
    assert snap["state"] == FAILED


def test_conflicts_keep_their_name_and_the_run_goes_on_with_a_warning(tmp_path):
    folder(tmp_path)
    host = RenameHost({JP1: "Same", JP2: "Same"})
    snap = finish(start(tmp_path, template(), host))
    assert snap["steps"][0]["state"] == WARNING
    assert "conflicto" in snap["steps"][0]["message"]
    assert names(tmp_path / "audios" / "se") == sorted([JP1 + ".mp3", JP2 + ".mp3"])
    assert snap["steps"][1]["state"] == OK


def test_a_rename_that_fails_is_partial_and_the_run_goes_on(tmp_path):
    folder(tmp_path)
    host = RenameHost()
    host.apply_error = JP2
    snap = finish(start(tmp_path, template(), host))
    assert snap["steps"][0]["state"] == PARTIAL
    assert host.alerts >= 1
    assert snap["steps"][1]["state"] == OK


def test_with_confirmation_it_waits_and_uses_the_edited_names(tmp_path):
    folder(tmp_path)
    host = RenameHost()
    runner = start(tmp_path, template(confirm=True), host)
    snap = wait_state(runner, 0, AWAITING)
    approval = snap["steps"][0]["approval"]
    assert [(r["old"], r["new"]) for r in approval] == [(JP1, "Track One"), (JP2, "Track Two")]
    assert names(tmp_path / "audios" / "se") == sorted([JP1 + ".mp3", JP2 + ".mp3"])  # aún nada
    assert all(t == "translate_filenames" for t, _ in host.calls)
    # Avisa (parpadeo + sonido), pero no como un fallo: no hay audiotools:pipeline:alert.
    assert host.alerts == 1
    assert not [e for e, _ in host.emitted if e == "audiotools:pipeline:alert"]

    runner.approve("run-1", [{"key": approval[0]["key"], "new": "First", "apply": True},
                             {"key": approval[1]["key"], "new": "Track Two", "apply": False}])
    snap = finish(runner)
    assert snap["state"] == OK
    assert names(tmp_path / "audios" / "se") == sorted(["First.mp3", JP2 + ".mp3"])
    assert snap["steps"][0]["approval"] is None


def test_cancelling_while_waiting_renames_nothing(tmp_path):
    folder(tmp_path)
    runner = start(tmp_path, template(confirm=True), RenameHost())
    wait_state(runner, 0, AWAITING)
    runner.cancel()
    snap = finish(runner)
    assert snap["steps"][0]["state"] == CANCELLED
    assert snap["state"] == CANCELLED
    assert names(tmp_path / "audios" / "se") == sorted([JP1 + ".mp3", JP2 + ".mp3"])


def test_approve_without_anything_waiting_is_an_error(tmp_path):
    runner = PipelineRunner(RenameHost(), PipelineStore(tmp_path / "_store"))
    with pytest.raises(ValueError):
        runner.approve("run-1", [])


def test_resume_keeps_the_renamed_sources(tmp_path):
    folder(tmp_path)
    host = RenameHost()
    host.run_error["transcribe"] = "boom"
    host.fail_inputs["transcribe"] = {"Track One", "Track Two"}
    runner = start(tmp_path, template(), host)
    snap = finish(runner)
    assert snap["steps"][0]["state"] == OK and snap["steps"][1]["state"] == FAILED

    host.run_error.clear()
    host.fail_inputs.clear()
    host.calls.clear()
    runner.resume(snap)
    snap = finish(runner)
    assert snap["state"] == OK
    assert all(t != "translate_filenames" for t, _ in host.calls)
    transcribe = next(o for t, o in host.calls if t == "transcribe")
    assert [Path(p).name for p in transcribe["file_paths"]] == ["Track One.mp3", "Track Two.mp3"]


# ── Validación y vista previa ─────────────────────────────────────────────────


def test_it_must_be_the_first_step():
    t = template()
    t["steps"].append(t["steps"].pop(0))
    issues = static_issues(parse(t))
    assert any("primer paso" in i["message"] and i["level"] == "error" for i in issues)
    assert not any("primer paso" in i["message"] for i in static_issues(parse(template())))


def test_it_needs_a_model():
    issues = static_issues(parse(template(model="")))
    assert any(i["step"] == "nombres" and "modelo" in i["message"] for i in issues if "step" in i)


def test_it_has_no_inputs():
    t = template()
    t["steps"][0]["inputs"] = {"audio": "source:voz"}
    with pytest.raises(ValueError):
        parse(t)


def test_preview_counts_the_names_to_translate(tmp_path):
    folder(tmp_path)
    touch(tmp_path / "images" / "cover.png", "x" * 500)
    info = preview(parse(template()), str(tmp_path), host=RenameHost())["steps"]["nombres"]
    assert info["outputs"] == 5      # 4 audios + la imagen
    assert info["to_translate"] == 2  # dos nombres distintos


# ── Toda la carpeta base ──────────────────────────────────────────────────────


def test_renames_every_file_and_folder_of_the_base_but_not_the_source_folders(tmp_path):
    for variant in ("SEあり", "SEなし"):
        touch(tmp_path / "audios" / variant / f"{JP1}.mp3")
    touch(tmp_path / "images" / "cover.png", "x" * 500)
    touch(tmp_path / "シナリオ.pdf")
    touch(tmp_path / "特典" / "おまけ" / f"{JP2}.mp3")
    host = RenameHost({JP1: "Track One", JP2: "Track Two", "シナリオ": "Script", "特典": "Bonus", "おまけ": "Extra"})
    snap = finish(start(tmp_path, template(), host))

    assert snap["state"] == OK
    top = names(tmp_path)  # además están el store y las salidas de los pasos (en inglés)
    assert {"Bonus", "Script.pdf", "audios", "images"} <= set(top)
    assert not {"特典", "シナリオ.pdf"} & set(top)
    assert names(tmp_path / "audios") == sorted(["SEあり", "SEなし"])  # las de las fuentes, igual
    assert names(tmp_path / "audios" / "SEあり") == ["Track One.mp3"]
    assert names(tmp_path / "Bonus" / "Extra") == ["Track Two.mp3"]
    sent = {f["name"]: f["is_dir"] for f in host.calls[0][1]["files"]}
    assert sent == {JP1 + ".mp3": False, JP2 + ".mp3": False, "シナリオ.pdf": False, "特典": True, "おまけ": True}
    transcribe = next(o for t, o in host.calls if t == "transcribe")
    assert [Path(p).name for p in transcribe["file_paths"]] == ["Track One.mp3"]
    step = snap["steps"][0]
    assert "4 archivo(s) y 2 carpeta(s) renombrado(s)" in step["message"]
    # En la matriz, solo los archivos de las fuentes (los audios y la imagen), no el pdf ni lo de 特典.
    assert sorted(Path(it["input"]).name for it in step["items"]) == sorted([JP1 + ".mp3", JP1 + ".mp3", "cover.png"])


def test_final_paths_follow_a_renamed_parent_folder(tmp_path):
    base = tmp_path
    old_file = str(base / "特典" / "a.mp3")
    renamed = [{"old": old_file, "new": str(base / "特典" / "b.mp3")},
               {"old": str(base / "特典"), "new": str(base / "Bonus")}]
    assert renames.final_paths(base, renamed, [old_file, str(base / "x.mp3")]) == {
        old_file.casefold(): str(base / "Bonus" / "b.mp3"),
    }


def test_protected_dirs_include_source_and_convention_folders_and_their_parents(tmp_path):
    out = renames.protected_dirs(tmp_path, ["本編/MP3"])
    assert str(tmp_path / "本編").casefold() in out and str(tmp_path / "本編" / "MP3").casefold() in out
    assert str(tmp_path / "audios" / "SEなし").casefold() in out
    assert str(tmp_path).casefold() not in out


def test_a_folder_and_a_file_with_the_same_name_do_not_clash(tmp_path):
    touch(tmp_path / "特典.pdf")
    touch(tmp_path / "特典" / "x.txt")
    files, dirs = renames.scan(tmp_path)
    gs = renames.groups(files, dirs)
    rows = renames.proposals(gs, {"特典": "Bonus", "dir:特典": "Bonus"})
    assert [r["conflict"] for r in rows] == [None, None]
