"""
Traducción reanudable:

- RemoteLlamaBackend se reconecta si la conexión se corta a mitad de una llamada y la repite
  (lo generado de la llamada cortada se descarta), sin reintentar los errores que reporta el
  mediador.
- TranslateRunner guarda un checkpoint por bloque y, al relanzar la misma cola, retoma en el
  bloque donde quedó (con el mismo work_info/título); con otra configuración empieza de cero.
- Los adaptadores de job cierran la sesión remota (before_done) ANTES de emitir el done.
"""
import json
import threading

import pytest

import config
from _fakes import EventCapture, FakeBackendBase
from core.models import ChaptersOptions, FilenamesOptions, TranslateOptions
from core.network.mediator_client import MediatorBusyError, MediatorConnectionLost, MediatorError
from core.translation import checkpoint
from core.translation.job import (
    resolve_translate,
    run_translate_chapters_job,
    run_translate_filenames_job,
    run_translate_job,
)
from core.translation.model_manager import ModelManager
from core.translation.remote_backend import RemoteLlamaBackend
from core.translation.runner import TranslateRunner


# ── RemoteLlamaBackend: reconexión ───────────────────────────────────────


class FakeMediator:
    """Sustituye a MediatorClient. `plan` = lista de lo que hace cada generate():
    "ok" (responde `text`), "drop" (manda medio texto y se corta), "error" (el mediador reporta)."""

    def __init__(self, plan, text="1: Hello"):
        self.plan = list(plan)
        self.text = text
        self.jobs = 0
        self.closed = 0
        self.released = 0
        self.progress_seen = []
        self.max_tokens_seen = []
        self.status = {"state": "idle", "job_id": None}
        self.create_errors = []

    def create_translate_job(self, cfg):
        if self.create_errors:
            raise self.create_errors.pop(0)
        self.jobs += 1
        return {"job_id": f"j{self.jobs}", "ws_path": f"/translate/jobs/j{self.jobs}/ws"}

    def open_translate_session(self, ws_path):
        return None

    def close_translate_session(self):
        self.closed += 1

    def get_status(self):
        return self.status

    def release_model(self):
        self.released += 1
        return {}

    def generate(self, system_prompt, user_message, temperature, progress=None, max_tokens=-1):
        self.progress_seen.append(progress)
        self.max_tokens_seen.append(max_tokens)
        step = self.plan.pop(0) if self.plan else "ok"
        if step == "drop":
            yield {"choices": [{"delta": {"content": "1: MEDIO"}}]}
            raise MediatorConnectionLost("se cortó")
        if step == "error":
            raise MediatorError("sin VRAM")
        yield {"choices": [{"delta": {"content": self.text}}]}


def backend_with(fake, delays=(0.0, 0.0, 0.0), logs=None):
    return RemoteLlamaBackend("h", 1, on_log=(logs.append if logs is not None else None),
                              reconnect_delays=delays, client=fake)


def translate_one(backend):
    manager = ModelManager(backend=backend)
    manager.load("m.gguf", 0, 2048)
    return manager.translate_block([{"id": 1, "text": "hola"}], "", "sys")[0]


def test_a_dropped_call_reconnects_and_repeats_only_that_call():
    fake = FakeMediator(["drop", "ok"])
    logs = []
    result = translate_one(backend_with(fake, logs=logs))
    # Lo que llegó antes del corte ("MEDIO") se descarta: el resultado es el de la llamada repetida.
    assert result == [{"id": 1, "text": "Hello"}]
    assert fake.jobs == 2  # una sesión nueva
    assert any("Reconectado" in line for line in logs)


def test_what_arrived_before_the_cut_is_discarded_not_mixed_in():
    # generate_text no reintenta por idioma (a diferencia de translate_block), así que acá se ve
    # directo si lo recibido antes del corte se mezcla con la llamada repetida.
    fake = FakeMediator(["drop", "ok"], text="Texto completo")
    manager = ModelManager(backend=backend_with(fake))
    manager.load("m.gguf", 0, 2048)
    streamed = []
    assert manager.generate_text("sys", "hola", on_stream=lambda t, text: streamed.append(text)) == "Texto completo"
    assert streamed[-1] == "Texto completo"


def test_an_error_reported_by_the_mediator_is_not_retried():
    fake = FakeMediator(["error"])
    with pytest.raises(MediatorError, match="sin VRAM"):
        translate_one(backend_with(fake))
    assert fake.jobs == 1


def test_it_gives_up_after_all_reconnect_attempts():
    fake = FakeMediator(["drop"])
    backend = backend_with(fake, delays=(0.0, 0.0))
    manager = ModelManager(backend=backend)
    manager.load("m.gguf", 0, 2048)
    fake.create_errors = [MediatorConnectionLost("sigue caído")] * 2
    with pytest.raises(MediatorConnectionLost, match="sigue caído"):
        manager.translate_block([{"id": 1, "text": "hola"}], "", "sys")


def test_a_call_that_keeps_dropping_does_not_loop_forever():
    fake = FakeMediator(["drop"] * 10)
    with pytest.raises(MediatorConnectionLost):
        translate_one(backend_with(fake))
    assert fake.jobs == 4  # la original + MAX_RECONNECTS_PER_CALL (3)


def test_a_busy_mediator_still_holding_our_old_session_is_released():
    fake = FakeMediator(["drop", "ok"])
    fake.status = {"state": "busy", "job_id": "j1"}  # todavía no notó que la sesión j1 murió
    translate_one(backend_with(fake))
    assert fake.released == 1


def test_a_busy_mediator_with_someone_elses_job_is_never_released():
    fake = FakeMediator(["drop", "ok"])
    fake.status = {"state": "busy", "job_id": "otro"}
    fake.create_errors = []
    backend = backend_with(fake)
    manager = ModelManager(backend=backend)
    manager.load("m.gguf", 0, 2048)
    fake.create_errors = [MediatorBusyError("ocupado")]  # el primer reintento choca con el otro job
    manager.translate_block([{"id": 1, "text": "hola"}], "", "sys")
    assert fake.released == 0
    assert fake.jobs == 2  # el segundo reintento entra


def test_cancel_interrupts_the_wait_between_reconnects():
    fake = FakeMediator(["drop"])
    backend = backend_with(fake, delays=(30.0,))
    manager = ModelManager(backend=backend)
    manager.load("m.gguf", 0, 2048)
    threading.Timer(0.1, manager.cancel).start()
    with pytest.raises(MediatorConnectionLost):
        manager.translate_block([{"id": 1, "text": "hola"}], "", "sys")  # sin cancel tardaría 30 s
    assert fake.jobs == 1


def test_progress_travels_with_each_generate():
    fake = FakeMediator(["ok"])
    backend = backend_with(fake)
    manager = ModelManager(backend=backend)
    manager.load("m.gguf", 0, 2048)
    manager.set_progress({"label": "a.srt · bloque 2/5", "block": 2, "blocks": 5})
    manager.translate_block([{"id": 1, "text": "hola"}], "", "sys")
    assert fake.progress_seen == [{"label": "a.srt · bloque 2/5", "block": 2, "blocks": 5}]


def test_block_calls_send_a_token_cap_to_the_mediator():
    fake = FakeMediator(["ok"])
    manager = ModelManager(backend=backend_with(fake))
    manager.load("m.gguf", 0, 2048)
    manager.translate_block([{"id": 1, "text": "hola"}], "", "sys")
    assert fake.max_tokens_seen == [ModelManager._max_tokens_for(1)]
    assert fake.max_tokens_seen[0] > 0


# ── TranslateRunner: checkpoint por bloque ───────────────────────────────


class BlockBackend(FakeBackendBase):
    """Responde cada línea del bloque con "<n>: EN <texto original>"; cuenta las llamadas; puede cancelar
    al runner en la llamada número `cancel_at` (1-based)."""

    def __init__(self, cancel_at=None):
        self.calls = 0
        self.cancel_at = cancel_at
        self.runner = None

    def create_chat_completion(self, messages, temperature, max_tokens=-1, stream=True):
        self.calls += 1
        if self.cancel_at and self.calls == self.cancel_at:
            self.runner.cancel()
        user = messages[1]["content"].split("[Block to translate]:\n")[-1]
        rows = [l.split(":", 1) for l in user.splitlines() if ":" in l and l.split(":", 1)[0].strip().isdigit()]
        text = "\n".join(f"{n.strip()}: EN {t.strip()}" for n, t in rows) or "info"
        return self.stream(text)


def make_srt(tmp_path, entries=6):
    src = tmp_path / "subs" / "a.srt"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("".join(f"{i}\n00:00:0{i},000 --> 00:00:0{i},500\nlinea {i}\n\n" for i in range(1, entries + 1)),
                   encoding="utf-8")
    return src


def run_queue(tmp_path, backend, base_prompt="Translate.", publisher="Pub"):
    src = make_srt(tmp_path)
    out = tmp_path / "out" / "a.srt"
    runner = TranslateRunner(backend=backend)
    backend.runner = runner
    done = threading.Event()
    result = {}
    logs = []

    def on_done(succeeded, total, cancelled):
        result.update(succeeded=succeeded, cancelled=cancelled)

    runner.run_queue(
        [(src, out)], base_prompt=base_prompt, raw_publisher_info=publisher, model="m.gguf",
        source_language="japanese", on_log=logs.append, on_queue_done=on_done,
        on_stats=lambda *_: done.set(),
    )
    assert done.wait(10)
    return out, result, logs


@pytest.fixture
def small_blocks(monkeypatch):
    monkeypatch.setattr(config, "TRANSLATION_BLOCK_SIZE", 2)  # 6 entradas -> 3 bloques


def test_a_cancelled_file_resumes_at_the_block_where_it_stopped(tmp_path, small_blocks):
    # llamada 1 = work info, 2 = bloque 1, 3 = bloque 2 (cancela durante esta: se completa y se corta)
    out, first, _ = run_queue(tmp_path, BlockBackend(cancel_at=3))
    assert first["cancelled"] is True and not out.exists()
    saved = checkpoint.load(checkpoint.path_for(out))
    assert saved is not None and saved.blocks_done == 2

    again = BlockBackend()
    out, second, logs = run_queue(tmp_path, again)
    assert second == {"succeeded": 1, "cancelled": False}
    assert again.calls == 1  # solo el bloque 3: ni work info ni los bloques ya hechos
    assert "EN linea 1" in out.read_text(encoding="utf-8") and "EN linea 6" in out.read_text(encoding="utf-8")
    assert not checkpoint.path_for(out).exists()  # se borra al escribir el .srt
    assert any("Reanudando desde el bloque 3/3" in l for l in logs)


def test_a_different_configuration_starts_the_file_over(tmp_path, small_blocks):
    out, _, _ = run_queue(tmp_path, BlockBackend(cancel_at=3))
    again = BlockBackend()
    _, second, logs = run_queue(tmp_path, again, base_prompt="Otro prompt.")
    assert second["succeeded"] == 1
    assert again.calls == 4  # work info + los 3 bloques
    assert not any("Reanudando" in l for l in logs)


def test_a_changed_source_srt_starts_over(tmp_path, small_blocks):
    out, _, _ = run_queue(tmp_path, BlockBackend(cancel_at=3))
    saved = checkpoint.load(checkpoint.path_for(out))
    saved.file_key = "otra"
    checkpoint.save(checkpoint.path_for(out), saved)
    again = BlockBackend()
    _, _, logs = run_queue(tmp_path, again)
    assert again.calls == 3  # work info reutilizado (misma cola) + los 3 bloques de nuevo
    assert any("otra configuración" in l for l in logs)


@pytest.mark.parametrize("content", ["no es json", "[]", json.dumps({"version": 99})])
def test_a_broken_checkpoint_is_ignored(tmp_path, content):
    path = tmp_path / "a.srt.partial.json"
    path.write_text(content, encoding="utf-8")
    assert checkpoint.load(path) is None


def test_checkpoint_round_trip(tmp_path):
    cp = checkpoint.Checkpoint("q", "f", "wi", "t", 2, [{"id": 1, "text": "x"}], "ctx")
    path = checkpoint.path_for(tmp_path / "x" / "a.srt")
    checkpoint.save(path, cp)
    assert checkpoint.load(path) == cp
    checkpoint.discard(path)
    checkpoint.discard(path)  # dos veces no falla
    assert not path.exists()


# ── before_done: la sesión remota se cierra antes del done ───────────────


class Capture(EventCapture):
    TOOL = "translate"


def _order_recorder():
    order = []

    class Cap(Capture):
        def __init__(self):
            super().__init__()
            self.job_events = type(self.job_events)(
                lambda n, d: (self.events.append((n, d)), n == "audiotools:done" and order.append("done")),
                "translate", "job-1",
            )
    return order, Cap()


class OneLineBackend(FakeBackendBase):
    def create_chat_completion(self, messages, temperature, max_tokens=-1, stream=True):
        return self.stream("1: Hello")


def test_srt_job_closes_before_done(tmp_path):
    src = make_srt(tmp_path, entries=1)
    opts = TranslateOptions.from_dict({"file_paths": [str(src)], "base_folder": str(tmp_path), "model": "m.gguf"})
    order, cap = _order_recorder()
    finished = threading.Event()
    run_translate_job(TranslateRunner(backend=OneLineBackend()), resolve_translate(opts), opts, cap.job_events,
                      cap.emit, on_finished=finished.set, before_done=lambda: order.append("close"))
    assert finished.wait(10)
    assert order == ["close", "done"]


def test_filenames_job_closes_before_done():
    from core.translation.filenames_runner import FilenameTranslateRunner

    files = [{"path": "C:/x/a.mp3", "name": "a.mp3", "is_dir": False, "needs_translation": True}]
    opts = FilenamesOptions.from_dict({"files": files, "model": "m.gguf"})
    order, cap = _order_recorder()
    finished = threading.Event()
    run_translate_filenames_job(FilenameTranslateRunner(backend=OneLineBackend()), opts, cap.job_events, cap.emit,
                                on_finished=finished.set, before_done=lambda: order.append("close"))
    assert finished.wait(10)
    assert order == ["close", "done"]


def test_a_failing_close_still_lets_done_through(tmp_path):
    src = make_srt(tmp_path, entries=1)
    opts = TranslateOptions.from_dict({"file_paths": [str(src)], "base_folder": str(tmp_path), "model": "m.gguf"})
    order, cap = _order_recorder()
    finished = threading.Event()

    def broken():
        raise OSError("ya no hay socket")

    run_translate_job(TranslateRunner(backend=OneLineBackend()), resolve_translate(opts), opts, cap.job_events,
                      cap.emit, on_finished=finished.set, before_done=broken)
    assert finished.wait(10)
    assert order == ["done"]
    assert any("No se pudo cerrar la sesión" in d.get("message", "") for n, d in cap.events if n == "audiotools:log")


# ── api.run_translate: remoto cierra la sesión antes del done, local no descarga ──


class RecordingRemote(OneLineBackend):
    order = []

    def __init__(self, host, port, on_log=None):
        self.loaded = False

    def load(self, model, n_gpu_layers, n_ctx):
        self.loaded = True

    def is_loaded(self):
        return self.loaded

    def unload(self):
        RecordingRemote.order.append("close")
        self.loaded = False


@pytest.mark.parametrize("target, expected", [
    ({"mode": "remote", "host": "10.0.0.5", "port": 8000}, ["close", "done"]),
    ({"mode": "local"}, ["done"]),
])
def test_api_run_translate_closes_a_remote_session_before_done(tmp_path, monkeypatch, target, expected):
    import api as api_mod
    from core.translation import remote_backend

    monkeypatch.setattr(remote_backend, "RemoteLlamaBackend", RecordingRemote)
    RecordingRemote.order = []
    a = api_mod.AudioToolsAPI()
    if target["mode"] == "local":
        monkeypatch.setattr(a._translate_runner, "_manager", ModelManager(backend=OneLineBackend()))
    finished = threading.Event()

    def observe(name, detail):
        if name == "audiotools:done":
            RecordingRemote.order.append("done")
        if name == "audiotools:translation:stats":
            finished.set()

    a._add_event_observer(observe)
    src = make_srt(tmp_path, entries=1)
    a.run_translate({"job_id": "t1", "file_paths": [str(src)], "base_folder": str(tmp_path),
                     "model": "m.gguf", "target": target})
    assert finished.wait(10)
    assert RecordingRemote.order == expected
