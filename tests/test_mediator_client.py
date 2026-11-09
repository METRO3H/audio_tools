"""Clasificación de las respuestas del mediador al crear un job (sin red)."""

import json

import pytest
import requests

from core.network.mediator_client import (
    MediatorBusyError,
    MediatorRejectedError,
    _handle_job_creation_response,
)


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
