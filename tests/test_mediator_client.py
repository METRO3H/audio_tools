"""Respuestas del mediador: creación de jobs y descubrimiento UDP (sin red)."""

import json

import pytest
import requests

from core.network import mediator_client
from core.network.mediator_client import (
    DiscoveredMediator,
    MediatorBusyError,
    MediatorRejectedError,
    _handle_job_creation_response,
    discover_mediator,
)


class FakeSocket:
    """Sustituye socket.socket en discover_mediator: contesta `reply` desde 10.0.0.5."""

    reply = b""

    def __init__(self, *a, **k):
        pass

    def setsockopt(self, *a):
        pass

    def settimeout(self, t):
        pass

    def sendto(self, data, addr):
        pass

    def recvfrom(self, n):
        return FakeSocket.reply, ("10.0.0.5", 50000)

    def close(self):
        pass


@pytest.fixture
def udp(monkeypatch):
    monkeypatch.setattr(mediator_client.socket, "socket", FakeSocket)
    return FakeSocket


def test_discovery_returns_the_mediator_that_answered(udp):
    udp.reply = json.dumps({"service": "audiotools-mediator", "port": 8765}).encode()
    assert discover_mediator() == DiscoveredMediator(host="10.0.0.5", port=8765)


@pytest.mark.parametrize("reply", [
    b"no es json",
    b"\xff\xfe",
    b"[]",
    b'"texto"',
    b'{"service": "otro", "port": 1}',
    b'{"service": "audiotools-mediator"}',
    b'{"service": "audiotools-mediator", "port": "ochenta"}',
    b'{"service": "audiotools-mediator", "port": null}',
    b'{"service": "audiotools-mediator", "port": 0}',
    b'{"service": "audiotools-mediator", "port": 70000}',
])
def test_discovery_ignores_any_invalid_answer(udp, reply):
    # Cualquier equipo de la red puede contestar al broadcast: una respuesta rara no debe
    # lanzar (api._check_mediator la llama fuera de su try y promete no lanzar nunca).
    udp.reply = reply
    assert discover_mediator() is None


def _response(status: int, body) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = (json.dumps(body) if not isinstance(body, str) else body).encode("utf-8")
    r.url = "http://mediador/jobs"
    return r


def test_201_devuelve_el_json_del_job():
    body = {"job_id": "abc", "job_number": 3, "ws_path": "/ws/abc"}
    assert _handle_job_creation_response(_response(201, body)) == body


@pytest.mark.parametrize("detail", [
    "El mediador está ocupado",
    "Ya hay un job EN CURSO desde otra PC",
])
def test_409_ocupado_o_en_curso_es_busy(detail):
    with pytest.raises(MediatorBusyError) as exc:
        _handle_job_creation_response(_response(409, {"detail": detail}))
    assert str(exc.value) == detail


def test_409_por_otro_motivo_es_rechazo_y_no_busy():
    with pytest.raises(MediatorRejectedError) as exc:
        _handle_job_creation_response(_response(409, {"detail": "Modelo no disponible"}))
    assert not isinstance(exc.value, MediatorBusyError)
    assert str(exc.value) == "Modelo no disponible"


def test_422_es_rechazo_con_el_detalle():
    with pytest.raises(MediatorRejectedError) as exc:
        _handle_job_creation_response(_response(422, {"detail": "beam_size inválido"}))
    assert str(exc.value) == "beam_size inválido"


def test_sin_json_el_detalle_es_el_texto_crudo():
    with pytest.raises(MediatorRejectedError) as exc:
        _handle_job_creation_response(_response(422, "Unprocessable"))
    assert str(exc.value) == "Unprocessable"


def test_json_sin_detail_usa_el_texto_completo():
    with pytest.raises(MediatorRejectedError) as exc:
        _handle_job_creation_response(_response(409, {"error": "x"}))
    assert str(exc.value) == '{"error": "x"}'


def test_otros_errores_http_suben_como_httperror():
    with pytest.raises(requests.HTTPError):
        _handle_job_creation_response(_response(500, {"detail": "boom"}))
