"""Respuestas del mediador: creación de jobs y descubrimiento UDP (sin red)."""

import json
import socket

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


TIMEOUT = object()  # en `replies`: esa espera vence sin respuesta (el aviso se perdió)


class FakeSocket:
    """
    Sustituye socket.socket en discover_mediator. `replies` es lo que va devolviendo recvfrom, en
    orden: bytes (una respuesta desde 10.0.0.5), TIMEOUT o una excepción. Agotada la lista, ya nadie
    contesta. `sent` junta los destinos de cada envío.
    """

    replies: list = []
    sent: list = []

    def __init__(self, *a, **k):
        pass

    def setsockopt(self, *a):
        pass

    def ioctl(self, *a):
        pass

    def settimeout(self, t):
        pass

    def sendto(self, data, addr):
        FakeSocket.sent.append(addr)

    def recvfrom(self, n):
        if not FakeSocket.replies:
            raise socket.timeout()
        item = FakeSocket.replies.pop(0)
        if item is TIMEOUT:
            raise socket.timeout()
        if isinstance(item, BaseException):
            raise item
        return item, ("10.0.0.5", 50000)

    def close(self):
        pass


@pytest.fixture
def udp(monkeypatch):
    monkeypatch.setattr(mediator_client.socket, "socket", FakeSocket)
    # Tiempos cortos: con un recvfrom que vence al instante, el bucle real giraría 3 s.
    monkeypatch.setattr(mediator_client, "DISCOVERY_TIMEOUT", 0.05)
    monkeypatch.setattr(mediator_client, "DISCOVERY_RESEND_INTERVAL", 0.0)
    monkeypatch.setattr(mediator_client, "_last_found", None)
    FakeSocket.replies = []
    FakeSocket.sent = []
    return FakeSocket


MEDIATOR = json.dumps({"service": "audiotools-mediator", "port": 8765}).encode()
BROADCAST = ("255.255.255.255", mediator_client.DISCOVERY_PORT)


def test_discovery_returns_the_mediator_that_answered(udp):
    udp.replies = [MEDIATOR]
    assert discover_mediator() == DiscoveredMediator(host="10.0.0.5", port=8765)
    assert udp.sent == [BROADCAST]


def test_discovery_resends_until_the_mediator_answers(udp):
    # Por Wi-Fi los primeros avisos se pierden: hay que volver a mandarlo, no solo esperar más.
    udp.replies = [TIMEOUT, TIMEOUT, MEDIATOR]
    assert discover_mediator() == DiscoveredMediator(host="10.0.0.5", port=8765)
    assert udp.sent == [BROADCAST] * 3


def test_discovery_gives_up_after_the_timeout(udp):
    assert discover_mediator(timeout=0.05) is None
    assert len(udp.sent) > 1


def test_discovery_keeps_waiting_after_an_answer_that_is_not_the_mediator(udp):
    udp.replies = [b'{"service": "otro", "port": 1}', MEDIATOR]
    assert discover_mediator() == DiscoveredMediator(host="10.0.0.5", port=8765)


def test_discovery_asks_the_last_mediator_directly_too(udp):
    udp.replies = [MEDIATOR]
    discover_mediator()
    udp.sent.clear()
    udp.replies = [MEDIATOR]
    discover_mediator()
    assert udp.sent == [("10.0.0.5", mediator_client.DISCOVERY_PORT), BROADCAST]


def test_a_closed_port_on_the_last_mediator_does_not_stop_the_search(udp):
    # Windows avisa "puerto inalcanzable" como ConnectionResetError en recvfrom.
    udp.replies = [MEDIATOR]
    discover_mediator()
    udp.replies = [ConnectionResetError(10054, "reset"), MEDIATOR]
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
    udp.replies = [reply]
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


@pytest.mark.parametrize("ws_path", ["/jobs/1a2b3c4d/ws", "/translate/jobs/1a2b3c4d/ws"])
def test_las_rutas_del_mediador_real_se_aceptan(ws_path):
    body = {"job_id": "1a2b3c4d", "job_number": 1, "ws_path": ws_path}
    assert _handle_job_creation_response(_response(201, body)) == body


@pytest.mark.parametrize("override", [
    {"ws_path": "@otro.host:9/x"},          # ws://IP:PORT@otro.host:9/x -> conecta a OTRO host
    {"ws_path": "//otro.host/x"},
    {"ws_path": "jobs/x/ws"},                # sin "/" inicial
    {"ws_path": "/jobs/../admin"},
    {"ws_path": "/jobs/x/ws?y=1"},
    {"ws_path": 5},
    {"job_id": "../../model"},              # se pega en /jobs/{job_id}/files
    {"job_id": "a/b"},
    {"job_id": ""},
    {"job_id": 7},
    {"ws_path": None},
])
def test_una_respuesta_con_rutas_no_validas_es_un_error(override):
    body = {"job_id": "1a2b3c4d", "job_number": 1, "ws_path": "/jobs/1a2b3c4d/ws", **override}
    with pytest.raises(mediator_client.MediatorError, match="respuesta no válida"):
        _handle_job_creation_response(_response(201, body))


def test_listen_no_cambia_de_host_por_el_ws_path(monkeypatch):
    # Defensa en profundidad: aunque llegara un ws_path raro, la URL siempre apunta al mediador.
    seen = []

    class WS:
        def recv(self):
            return json.dumps({"type": "done"})

        def close(self):
            pass

    monkeypatch.setattr(mediator_client.ws_lib, "create_connection", lambda url, timeout=None: seen.append(url) or WS())
    with pytest.raises(mediator_client.MediatorError):
        mediator_client.MediatorClient("192.168.1.20", 8765).listen("@evil.example:9/x", lambda m: None)
    assert seen == []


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
