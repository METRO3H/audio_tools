"""api.open_file / api.open_folder: las rutas se normalizan antes de dárselas a Windows."""
import os
import subprocess

import pytest


@pytest.fixture
def api():
    from api import AudioToolsAPI

    return AudioToolsAPI()


def test_open_file_normalizes_forward_slashes(api, monkeypatch):
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    api.open_file("C:/Obra/videos")
    assert opened == [os.path.normpath("C:/Obra/videos")]


def test_open_folder_selects_the_file_with_a_normalized_path(api, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: calls.append(args))
    api.open_folder("C:/Obra/videos/01.mp4")
    assert calls == [["explorer", "/select,", os.path.normpath("C:/Obra/videos/01.mp4")]]
