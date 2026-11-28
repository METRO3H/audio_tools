"""
Arranque de la app: importar api.py no debe cargar las librerías pesadas de los modelos.

faster_whisper (y con él ctranslate2, transformers y torch) tarda ~12 s en importarse; si vuelve
a importarse al arrancar, la ventana tarda eso en aparecer. Se prueba en un proceso aparte porque
otros tests ya pueden haber metido estos módulos (o sus stubs) en sys.modules.
"""
import subprocess
import sys
import types
from pathlib import Path

from core.transcription import whisper_runner

ROOT = Path(__file__).resolve().parent.parent
HEAVY = ("faster_whisper", "ctranslate2", "transformers", "torch", "llama_cpp")


def test_importar_api_no_carga_librerias_de_modelos():
    code = (
        "import sys, api\n"
        f"print(','.join(m for m in {HEAVY!r} if m in sys.modules))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""


def test_el_modelo_se_importa_de_faster_whisper_al_cargarlo(monkeypatch):
    created = []

    class FakeModel:
        def __init__(self, size, device, compute_type):
            created.append((size, device, compute_type))

    stub = types.ModuleType("faster_whisper")
    stub.WhisperModel = FakeModel
    monkeypatch.setitem(sys.modules, "faster_whisper", stub)
    monkeypatch.setattr(whisper_runner, "WhisperModel", None)

    model = whisper_runner.WhisperRunner()._get_model("small", "cpu", "int8")

    assert isinstance(model, FakeModel)
    assert created == [("small", "cpu", "int8")]
