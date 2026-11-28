"""
Pipeline: de dónde toman los archivos las fuentes de audio (las carpetas SEあり/SEなし de las obras
japonesas) y la carpeta elegida a mano para una ejecución («Cambiar carpeta…»).
"""
from pathlib import Path

import pytest

from core.pipeline.defaults import asmr_template
from core.pipeline.sources import parse_folders, resolve_source
from core.pipeline.validate import preview
from tests.test_pipeline import FakeHost, parse, run_pipeline, touch


def sources():
    return {s.id: s for s in parse(asmr_template()).sources}


@pytest.mark.parametrize("voice,final", [("SEなし", "SEあり"), ("SE無し", "SE有り")])
def test_japanese_se_folders_count_as_the_variants(tmp_path, voice, final):
    touch(tmp_path / "audios" / voice / "01.mp3")
    touch(tmp_path / "audios" / final / "01.mp3")
    src = sources()
    v, f = resolve_source(src["voz"], tmp_path), resolve_source(src["final"], tmp_path)
    assert (v.folder, f.folder) == (f"audios/{voice}", f"audios/{final}")
    assert [Path(a.path).parent.name for a in v.artifacts] == [voice]
    assert [Path(a.path).parent.name for a in f.artifacts] == [final]


def test_the_convention_wins_over_the_japanese_names(tmp_path):
    touch(tmp_path / "audios" / "noSe" / "01.mp3")
    touch(tmp_path / "audios" / "SEなし" / "02.mp3")
    assert resolve_source(sources()["voz"], tmp_path).folder == "audios/noSe"


def test_without_variant_folders_it_still_uses_audios(tmp_path):
    touch(tmp_path / "audios" / "01.mp3")
    r = resolve_source(sources()["final"], tmp_path)
    assert r.folder == "audios" and len(r.artifacts) == 1


def test_a_chosen_folder_replaces_the_rule(tmp_path):
    touch(tmp_path / "MP3" / "SEなし" / "01.mp3")
    touch(tmp_path / "MP3" / "SEなし" / "notes.txt")
    r = resolve_source(sources()["voz"], tmp_path, "MP3/SEなし")
    assert r.folder == "MP3/SEなし" and [Path(a.path).name for a in r.artifacts] == ["01.mp3"]


def test_a_chosen_folder_for_the_background_image_still_takes_one(tmp_path):
    from core.pipeline.model import Source

    touch(tmp_path / "arte" / "grande.png", "x" * 900)
    touch(tmp_path / "arte" / "chica.png", "x" * 10)
    r = resolve_source(Source("img", "Imagen", "image", "images"), tmp_path, "arte")
    assert [Path(a.path).name for a in r.artifacts] == ["chica.png"]


def test_parse_folders_rejects_paths_outside_the_base_and_unknown_sources():
    tpl = parse(asmr_template())
    assert parse_folders({"voz": r"MP3\SEなし"}, tpl.sources) == {"voz": "MP3/SEなし"}
    with pytest.raises(ValueError, match="Audios voz"):
        parse_folders({"voz": "../otra"}, tpl.sources)
    with pytest.raises(ValueError, match="no existe"):
        parse_folders({"nada": "x"}, tpl.sources)


def test_preview_uses_the_chosen_folder_and_reports_a_bad_one(tmp_path):
    touch(tmp_path / "MP3" / "a" / "01.mp3")
    touch(tmp_path / "MP3" / "b" / "01.mp3")
    touch(tmp_path / "images" / "c.png")
    tpl = parse(asmr_template())
    out = preview(tpl, str(tmp_path), folders={"voz": "MP3/a", "final": "MP3/b"})
    assert out["sources"]["voz"]["folder"] == "MP3/a" and len(out["sources"]["final"]["files"]) == 1
    bad = preview(tpl, str(tmp_path), folders={"voz": "C:/fuera"})
    assert any(i["level"] == "error" and "relativa" in i["message"] for i in bad["issues"])


def test_the_run_uses_the_chosen_folders(tmp_path):
    touch(tmp_path / "MP3" / "a" / "01.mp3")
    touch(tmp_path / "MP3" / "b" / "01.mp3")
    touch(tmp_path / "images" / "c.png")
    t = asmr_template()
    t["steps"][1]["params"]["model"] = "m.gguf"
    host = FakeHost()
    from core.pipeline.runner import PipelineRunner
    from core.pipeline.store import PipelineStore

    runner = PipelineRunner(host, PipelineStore(tmp_path / "_store"))
    runner.start(parse(t), str(tmp_path), {"raw_title": "T"}, {}, "run-1", {"voz": "MP3/a", "final": "MP3/b"})
    runner._thread.join(10)
    snap = runner.snapshot()
    assert snap["sources"]["voz"]["folder"] == "MP3/a"
    transcribe = next(o for tool, o in host.calls if tool == "transcribe")
    assert [Path(p).parent.name for p in transcribe["file_paths"]] == ["a"]
    assert snap["state"] == "ok"
