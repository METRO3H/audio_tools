"""
tests/_fakes.py
---------------
Dobles compartidos por los tests de traducción (antes copiados en cada archivo).

    FakeBackendBase  TranslationBackend sin modelo: los métodos triviales y `stream(text)`,
                     que devuelve la respuesta en dos chunks como un stream real. Cada test
                     deriva y define su propio create_chat_completion (qué responder).
    EventCapture     guarda los eventos emitidos por un job; `TOOL` lo fija cada test.
    wait_for_done    espera el `audiotools:done` de un job que corre en otro hilo.
"""

import threading

import pytest

from core.jobs import JobEvents


class FakeBackendBase:
    def list_models(self):
        return ["fake.gguf"]

    def load(self, model, n_gpu_layers, n_ctx):
        pass

    def unload(self):
        pass

    def is_loaded(self):
        return True

    def get_vram_snapshot(self):
        return None

    @staticmethod
    def stream(text):
        mid = len(text) // 2
        return iter([{"choices": [{"delta": {"content": text[:mid]}}]},
                     {"choices": [{"delta": {"content": text[mid:]}}]}])


class EventCapture:
    TOOL = ""

    def __init__(self, job_id="job-1"):
        self.events = []
        self.finished = 0
        self.job_events = JobEvents(lambda n, d: self.events.append((n, d)), self.TOOL, job_id)

    def emit(self, name, detail):
        self.events.append((name, detail))

    def names(self):
        return [n for n, _ in self.events]

    def of(self, name):
        return [d for n, d in self.events if n == name]


def wait_for_done(cap):
    for _ in range(200):
        if "audiotools:done" in cap.names():
            return
        threading.Event().wait(0.05)
    pytest.fail("el job no terminó a tiempo")
