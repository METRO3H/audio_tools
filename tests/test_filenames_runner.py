import pytest

from core.translation.filenames_runner import FilenameTranslateRunner


def test_sanitize_replaces_windows_invalid_chars_with_readable_equivalents():
    # La regla vive en core/filenames.py (compartida con Diverge); aquí solo se fija
    # que el renombrador la use.
    assert FilenameTranslateRunner._sanitize('A: "B"  /  C?*') == "A - 'B' - C"
    assert FilenameTranslateRunner._sanitize("AC/DC en vivo") == "AC-DC en vivo"


@pytest.mark.parametrize("raw", ["", "   ", "???", ":", "***"])
def test_sanitize_falls_back_to_untitled_when_nothing_is_left(raw):
    assert FilenameTranslateRunner._sanitize(raw) == "untitled"


def test_unique_path_appends_counter_before_extension(tmp_path):
    (tmp_path / "x.txt").write_text("1")
    (tmp_path / "x (2).txt").write_text("2")
    assert FilenameTranslateRunner._unique_path(tmp_path / "x.txt") == tmp_path / "x (3).txt"
    assert FilenameTranslateRunner._unique_path(tmp_path / "free.txt") == tmp_path / "free.txt"


def test_apply_renames_processes_children_before_parents(tmp_path):
    folder = tmp_path / "旧"
    folder.mkdir()
    file = folder / "ファイル.txt"
    file.write_text("data")

    result = FilenameTranslateRunner().apply_renames([
        (str(folder), "new_dir"),          # el padre va primero en la lista a propósito
        (str(file), "new_file.txt"),
    ])

    assert result["errors"] == []
    assert [r["old"] for r in result["renamed"]] == [str(file), str(folder)]
    assert (tmp_path / "new_dir" / "new_file.txt").read_text() == "data"


def test_apply_renames_resolves_collisions_and_reports_errors(tmp_path):
    (tmp_path / "taken.txt").write_text("existing")
    src = tmp_path / "src.txt"
    src.write_text("src")

    result = FilenameTranslateRunner().apply_renames([
        (str(src), "taken.txt"),
        (str(tmp_path / "missing.txt"), "whatever.txt"),
    ])

    assert (tmp_path / "taken (2).txt").read_text() == "src"
    assert (tmp_path / "taken.txt").read_text() == "existing"
    assert len(result["renamed"]) == 1
    assert len(result["errors"]) == 1 and result["errors"][0]["path"].endswith("missing.txt")


def test_apply_renames_leaves_alone_a_file_whose_name_does_not_change(tmp_path):
    # Pasa cuando el modelo no pudo traducir (deja el original) o el usuario no editó el nombre:
    # antes _unique_path encontraba al propio archivo y lo renombraba a "same (2).txt".
    same = tmp_path / "same.txt"
    same.write_text("x")
    other = tmp_path / "otro.txt"
    other.write_text("y")

    result = FilenameTranslateRunner().apply_renames([(str(same), "same.txt"), (str(other), "nuevo.txt")])

    assert sorted(p.name for p in tmp_path.iterdir()) == ["nuevo.txt", "same.txt"]
    assert same.read_text() == "x"
    assert result == {"renamed": [{"old": str(other), "new": str(tmp_path / "nuevo.txt")}], "errors": []}


def test_apply_renames_allows_a_change_of_case_only(tmp_path):
    # En Windows "foo.txt" y "Foo.txt" son el mismo archivo: antes _unique_path lo veía como
    # colisión y dejaba "foo (2).txt".
    src = tmp_path / "Foo.txt"
    src.write_text("x")
    result = FilenameTranslateRunner().apply_renames([(str(src), "foo.txt")])
    assert [p.name for p in tmp_path.iterdir()] == ["foo.txt"]
    assert result == {"renamed": [{"old": str(src), "new": str(tmp_path / "foo.txt")}], "errors": []}


@pytest.mark.parametrize("typed, expected", [
    ("..\\fuera.txt", "..-fuera.txt"),
    ("../fuera.txt", "..-fuera.txt"),
    ("AC/DC.txt", "AC-DC.txt"),
    ("C:\\Windows\\x.txt", "C - -Windows-x.txt"),
])
def test_apply_renames_keeps_an_edited_name_inside_its_folder(tmp_path, typed, expected):
    # El nombre que el usuario edita en la vista previa llega tal cual: se limpia igual que los
    # traducidos (sanitize_name), así un separador nunca saca el archivo de su carpeta.
    folder = tmp_path / "serie"
    folder.mkdir()
    src = folder / "a.txt"
    src.write_text("x")
    result = FilenameTranslateRunner().apply_renames([(str(src), typed)])
    assert [p.name for p in folder.iterdir()] == [expected]
    assert [p.name for p in tmp_path.iterdir()] == ["serie"]
    assert result["errors"] == []


@pytest.mark.parametrize("typed", ["", "   ", ".", "..", "???"])
def test_apply_renames_rejects_a_name_that_is_not_a_name(tmp_path, typed):
    src = tmp_path / "a.txt"
    src.write_text("x")
    result = FilenameTranslateRunner().apply_renames([(str(src), typed)])
    assert src.exists()
    assert result["renamed"] == []
    assert len(result["errors"]) == 1 and result["errors"][0]["path"] == str(src)


def test_apply_renames_still_avoids_a_different_file_with_that_name(tmp_path):
    (tmp_path / "taken.txt").write_text("otro")
    src = tmp_path / "src.txt"
    src.write_text("x")
    FilenameTranslateRunner().apply_renames([(str(src), "TAKEN.txt")])
    assert (tmp_path / "taken.txt").read_text() == "otro"
    assert (tmp_path / "TAKEN (2).txt").read_text() == "x"


def test_scan_flags_non_english_names_and_ignores_extension(tmp_path):
    (tmp_path / "こんにちは世界.mp3").write_text("")
    (tmp_path / "hello world.mp3").write_text("")
    sub = tmp_path / "サブフォルダ"
    sub.mkdir()
    (sub / "音声ファイル.wav").write_text("")

    by_name = {r["name"]: r for r in FilenameTranslateRunner().scan(tmp_path)}

    assert by_name["こんにちは世界.mp3"]["needs_translation"] is True
    assert by_name["こんにちは世界.mp3"]["detected_lang"] == "ja"
    assert by_name["hello world.mp3"]["needs_translation"] is False
    assert by_name["サブフォルダ"]["is_dir"] is True and by_name["サブフォルダ"]["needs_translation"] is True
    assert by_name["音声ファイル.wav"]["relative_path"].replace("\\", "/") == "サブフォルダ/音声ファイル.wav"


# ── Carpetas o archivos en uso (WinError 5 / 32) ─────────────────────────────


import sys
from pathlib import Path as _Path

import pytest


def _flaky_rename(monkeypatch, locked: _Path, failures: int, exc_factory):
    """Path.rename falla `failures` veces para `locked` y después funciona."""
    real = _Path.rename
    calls = {"n": 0}

    def rename(self, target):
        if _Path(self) == locked and calls["n"] < failures:
            calls["n"] += 1
            raise exc_factory()
        return real(self, target)

    monkeypatch.setattr(_Path, "rename", rename)
    return calls


def _runner_without_waits():
    runner = FilenameTranslateRunner()
    runner._sleep = lambda seconds: None
    return runner


def test_a_momentary_lock_is_retried_and_the_rename_succeeds(tmp_path, monkeypatch):
    folder = tmp_path / "購入特典"
    folder.mkdir()
    calls = _flaky_rename(monkeypatch, folder, 2, lambda: PermissionError(13, "Access is denied"))
    waits = []
    runner = FilenameTranslateRunner()
    runner._sleep = waits.append

    result = runner.apply_renames([(str(folder), "Purchase Bonus")])

    assert result["errors"] == []
    assert (tmp_path / "Purchase Bonus").is_dir()
    assert calls["n"] == 2 and waits == [0.5, 0.5]


def test_a_lock_that_does_not_go_away_reports_a_clear_error_with_the_new_name(tmp_path, monkeypatch):
    folder = tmp_path / "購入特典"
    folder.mkdir()
    calls = _flaky_rename(monkeypatch, folder, 99, lambda: PermissionError(13, "Access is denied"))

    result = _runner_without_waits().apply_renames([(str(folder), "Purchase Bonus")])

    assert calls["n"] == FilenameTranslateRunner.RENAME_ATTEMPTS
    [err] = result["errors"]
    assert err["path"] == str(folder) and err["new_name"] == "Purchase Bonus" and err["in_use"] is True
    assert "está en uso" in err["error"] and "Explorador" in err["error"] and "Reintentar fallidos" in err["error"]
    assert folder.is_dir()


def test_a_file_in_use_by_another_program_gets_its_own_message(tmp_path, monkeypatch):
    src = tmp_path / "音声.mp3"
    src.write_text("x")

    def sharing_violation():
        exc = OSError(13, "The process cannot access the file because it is being used by another process")
        exc.winerror = 32
        return exc

    _flaky_rename(monkeypatch, src, 99, sharing_violation)
    [err] = _runner_without_waits().apply_renames([(str(src), "audio.mp3")])["errors"]
    assert err["in_use"] is True and "otro programa lo tiene abierto" in err["error"]


def test_other_errors_are_not_retried(tmp_path, monkeypatch):
    missing = tmp_path / "missing.txt"
    calls = {"n": 0}
    real = _Path.rename

    def rename(self, target):
        calls["n"] += 1
        return real(self, target)

    monkeypatch.setattr(_Path, "rename", rename)
    [err] = _runner_without_waits().apply_renames([(str(missing), "x.txt")])["errors"]
    assert calls["n"] == 1
    assert err["in_use"] is False and err["error"] == "Ya no existe «missing.txt» (¿se movió o se renombró por fuera?)."


def test_retrying_only_the_failed_ones_works_after_the_children_were_renamed(tmp_path, monkeypatch):
    # El caso real: la carpeta falla (en uso) pero lo de adentro ya se renombró; reintentar SOLO la
    # carpeta, con la ruta y el nombre que trae el error, funciona.
    folder = tmp_path / "購入特典"
    folder.mkdir()
    inner = folder / "特典.txt"
    inner.write_text("x")
    _flaky_rename(monkeypatch, folder, 3, lambda: PermissionError(13, "Access is denied"))
    runner = _runner_without_waits()

    first = runner.apply_renames([(str(folder), "Purchase Bonus"), (str(inner), "bonus.txt")])
    assert [_Path(r["new"]).name for r in first["renamed"]] == ["bonus.txt"]
    [err] = first["errors"]

    second = runner.apply_renames([(err["path"], err["new_name"])])
    assert second["errors"] == []
    assert (tmp_path / "Purchase Bonus" / "bonus.txt").read_text() == "x"


@pytest.mark.skipif(sys.platform != "win32", reason="el bloqueo de carpetas con archivos abiertos es de Windows")
def test_real_windows_folder_with_an_open_file_inside(tmp_path):
    folder = tmp_path / "購入特典"
    folder.mkdir()
    inner = folder / "特典.txt"
    inner.write_text("x")
    runner = _runner_without_waits()

    with open(inner, "rb"):
        [err] = runner.apply_renames([(str(folder), "Purchase Bonus")])["errors"]
        assert err["in_use"] is True and "está en uso" in err["error"]

    assert runner.apply_renames([(err["path"], err["new_name"])])["errors"] == []
    assert (tmp_path / "Purchase Bonus" / "特典.txt").exists()
