"""
Transcripción remota reanudable (lado cliente):

- MediatorClient.listen distingue "se cortó" (reintentable) de "el job ya no existe", pide al
  reconectar lo que falta (?have=) y confirma el done (ack) solo si se aceptó.
- RemoteWhisperRunner se reconecta y no da por perdidos los resultados; reutiliza audios que el
  mediador ya tiene; reintenta una subida cortada; y suelta el job (antes de avisar el done) si se
  cancela o falla a mitad.
"""
import json
import threading

import pytest
import requests

from core.models import TranscribeOptions
from core.network import mediator_client
from core.network.mediator_client import MediatorClient, MediatorConnectionLost, MediatorJobGone
from core.transcription import remote_whisper_runner
from core.transcription.job import resolve_transcribe, run_transcription
from core.transcription.transcribe_action import TranscribeAction

from _fakes import EventCapture


# ── MediatorClient.listen ────────────────────────────────────────────────


class FakeWs:
    def __init__(self, messages):
        self.messages = [json.dumps(m) if isinstance(m, dict) else m for m in messages]
        self.sent = []

    def recv(self):
        if not self.messages:
            return ""
        item = self.messages.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def send(self, data):
        self.sent.append(json.loads(data))

    def close(self):
        pass


@pytest.fixture
def ws(monkeypatch):
    box = {"urls": []}

    def connect(url, timeout=None):
        box["urls"].append(url)
        if "error" in box:
            raise box["error"]
        return box["ws"]

    monkeypatch.setattr(mediator_client.ws_lib, "create_connection", connect)
    return box


def test_listen_acks_the_done(ws):
    ws["ws"] = FakeWs([{"type": "log", "message": "x"}, {"type": "done", "success": True}])
    seen = []
    MediatorClient("10.0.0.5", 9000).listen("/jobs/j1/ws", seen.append)
    assert [m["type"] for m in seen] == ["log", "done"]
    assert ws["ws"].sent == [{"type": "ack"}]


def test_listen_does_not_ack_a_done_the_handler_rejected(ws):
    ws["ws"] = FakeWs([{"type": "done", "success": True}])

    def handler(message):
        raise RuntimeError("faltan resultados")

    with pytest.raises(RuntimeError):
        MediatorClient("10.0.0.5", 9000).listen("/jobs/j1/ws", handler)
    assert ws["ws"].sent == []


def test_a_connection_closed_before_done_is_a_lost_connection(ws):
    ws["ws"] = FakeWs([{"type": "log", "message": "x"}])  # después, recv() == "" (cerrado)
    with pytest.raises(MediatorConnectionLost):
        MediatorClient("10.0.0.5", 9000).listen("/jobs/j1/ws", lambda m: None)


def test_a_rejected_handshake_means_the_job_is_gone(ws):
    ws["error"] = mediator_client.ws_lib.WebSocketBadStatusException("Handshake status %d %s", 403, "Forbidden")
    with pytest.raises(MediatorJobGone):
        MediatorClient("10.0.0.5", 9000).listen("/jobs/j1/ws", lambda m: None)


def test_reconnecting_tells_the_mediator_which_results_it_has(ws):
    ws["ws"] = FakeWs([{"type": "done", "success": True}])
    MediatorClient("10.0.0.5", 9000).listen("/jobs/j1/ws", lambda m: None, have=[2, 0])
    assert ws["urls"] == ["ws://10.0.0.5:9000/jobs/j1/ws?have=0,2"]


def test_generate_sends_the_progress_only_when_there_is_one(ws):
    ws["ws"] = FakeWs([{"type": "ready"}, {"type": "delta", "text": "hi"}, {"type": "result"},
                       {"type": "result"}])
    client = MediatorClient("10.0.0.5", 9000)
    client.open_translate_session("/translate/jobs/j1/ws")
    assert list(client.generate("s", "u", 0.3, progress={"label": "a"})) == [{"choices": [{"delta": {"content": "hi"}}]}]
    list(client.generate("s", "u", 0.3))
    assert ws["ws"].sent[0]["progress"] == {"label": "a"} and "progress" not in ws["ws"].sent[1]


def test_generate_sends_max_tokens_only_when_positive(ws):
    ws["ws"] = FakeWs([{"type": "ready"}, {"type": "result"}, {"type": "result"}])
    client = MediatorClient("10.0.0.5", 9000)
    client.open_translate_session("/translate/jobs/j1/ws")
    list(client.generate("s", "u", 0.3, max_tokens=400))
    list(client.generate("s", "u", 0.3))
    assert ws["ws"].sent[0]["max_tokens"] == 400 and "max_tokens" not in ws["ws"].sent[1]


# ── RemoteWhisperRunner ──────────────────────────────────────────────────


class Probe:
    def __call__(self, path):
        return 2.0


class Capture(EventCapture):
    TOOL = "transcribe"

    def emit_file_log(self, index, message):
        self.events.append(("file_log", {"index": index, "message": message}))


class Client:
    """MediatorClient simulado: `listens` = una función por conexión que recibe el handler (y
    `have`) y emite mensajes; puede lanzar para simular un corte."""

    def __init__(self, host, port):
        self.host, self.port = host, port
        self.calls = []
        Client.last = self

    def create_job(self, job_config, files_expected):
        return {"job_id": "j1", "job_number": 1, "ws_path": "/jobs/j1/ws"}

    def reuse_file(self, job_id, sha256, filename, duration):
        self.calls.append(("reuse", filename))
        return {"file_index": 0} if filename in Client.cached else None

    def upload_file(self, job_id, path, duration, on_slow=None):
        self.calls.append(("upload", path.name))
        if Client.upload_failures:
            raise Client.upload_failures.pop(0)

    def listen(self, ws_path, on_message, have=None):
        self.calls.append(("listen", None if have is None else list(have)))
        Client.listens.pop(0)(on_message)

    def request_cancel(self):
        pass

    def cancel_job(self, job_id):
        self.calls.append(("cancel_job", job_id))
        Client.on_cancel_job()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(remote_whisper_runner, "MediatorClient", Client)
    Client.cached = set()
    Client.upload_failures = []
    Client.listens = []
    Client.on_cancel_job = lambda: None
    return Client


def result(i):
    return {"type": "result", "file_index": i, "segments": [{"start": 0, "end": 1.0, "text": f"t{i}"}]}


def run(tmp_path, names=("a.mp3", "b.mp3"), runner_box=None, cap=None):
    folder = tmp_path / "audios"
    folder.mkdir(exist_ok=True)
    for n in names:
        (folder / n).write_bytes(n.encode())
    opts = TranscribeOptions.from_dict({
        "file_paths": [str(folder / n) for n in names], "base_folder": str(tmp_path),
        "durations": [2.0] * len(names), "target": {"mode": "remote", "host": "h", "port": 1},
    })
    configs = resolve_transcribe(opts, Probe())
    plan = TranscribeAction().plan(configs)
    runner = remote_whisper_runner.RemoteWhisperRunner("h", 1, reconnect_delays=(0.0, 0.0), upload_retry_delays=(0.0,))
    if runner_box is not None:
        runner_box["runner"] = runner
    cap, finished = cap or Capture(), threading.Event()
    run_transcription(runner, configs, plan, cap.job_events, cap.emit_file_log, finished.set)
    assert finished.wait(10)
    return cap, plan


def done_of(cap):
    return [d for n, d in cap.events if n == "audiotools:done"][-1]


def test_a_dropped_connection_reconnects_and_keeps_what_arrived(tmp_path, client):
    def first(handle):
        handle(result(0))
        raise MediatorConnectionLost("se cortó")

    def second(handle):
        handle(result(0))  # el mediador puede repetirlo al reconectar: no es un error
        handle(result(1))
        handle({"type": "done", "success": True})

    client.listens = [first, second]
    cap, plan = run(tmp_path)
    assert done_of(cap)["success"] is True
    assert ("listen", [0]) in client.last.calls  # pidió lo que le faltaba
    assert all(f.output.exists() for f in plan.files)


def test_a_done_with_missing_results_reconnects_to_fetch_them(tmp_path, client):
    def first(handle):
        handle(result(0))
        handle({"type": "done", "success": True})  # el result 1 se perdió en un corte

    def second(handle):
        handle(result(1))
        handle({"type": "done", "success": True})

    client.listens = [first, second]
    cap, plan = run(tmp_path)
    assert done_of(cap)["success"] is True
    assert all(f.output.exists() for f in plan.files)


def test_a_repeated_result_without_reconnecting_is_still_a_protocol_error(tmp_path, client):
    def only(handle):
        handle(result(0))
        handle(result(0))
        handle({"type": "done", "success": True})

    client.listens = [only]
    cap, _ = run(tmp_path)
    assert done_of(cap)["success"] is False and "índice de archivo" in done_of(cap)["error"]


def test_it_gives_up_after_the_reconnect_attempts_and_releases_the_job(tmp_path, client):
    def drop(handle):
        raise MediatorConnectionLost("caído")

    client.listens = [drop, drop, drop]
    cap, _ = run(tmp_path)
    detail = done_of(cap)
    assert detail["success"] is False and "no se pudo retomar" in detail["error"]
    assert ("cancel_job", "j1") in client.last.calls


def test_a_job_the_mediator_lost_is_an_error_without_releasing(tmp_path, client):
    def gone(handle):
        raise MediatorJobGone("ya no está")

    client.listens = [gone]
    cap, _ = run(tmp_path)
    assert done_of(cap)["error"] == "ya no está"
    assert not any(c[0] == "cancel_job" for c in client.last.calls)


def test_audio_the_mediator_already_has_is_not_uploaded_again(tmp_path, client):
    client.cached = {"a.mp3"}
    client.listens = [lambda h: (h(result(0)), h(result(1)), h({"type": "done", "success": True}))]
    run(tmp_path)
    assert ("upload", "a.mp3") not in client.last.calls and ("upload", "b.mp3") in client.last.calls


def test_a_cut_upload_is_retried(tmp_path, client):
    client.upload_failures = [requests.ConnectionError("reset")]
    client.listens = [lambda h: (h(result(0)), h({"type": "done", "success": True}))]
    cap, _ = run(tmp_path, names=("a.mp3",))
    assert done_of(cap)["success"] is True
    assert [c for c in client.last.calls if c[0] == "upload"] == [("upload", "a.mp3"), ("upload", "a.mp3")]


def test_cancelling_during_the_upload_releases_the_job_before_reporting_done(tmp_path, client):
    box = {}
    order = []
    cap = Capture()
    # Al soltar el job, ¿ya se había avisado el done?
    client.on_cancel_job = lambda: order.append(("cancel_job", "audiotools:done" in cap.names()))
    original = Client.upload_file

    def upload_and_cancel(self, *a, **k):
        original(self, *a, **k)
        box["runner"].cancel()

    client.upload_file = upload_and_cancel
    try:
        run(tmp_path, names=("a.mp3",), runner_box=box, cap=cap)
    finally:
        client.upload_file = original
    detail = done_of(cap)
    assert detail["cancelled"] is True
    # Se soltó el job ANTES de avisar el done: quien lo espera ya encuentra el mediador libre.
    assert order == [("cancel_job", False)]
    assert not any(c[0] == "listen" for c in client.last.calls)
