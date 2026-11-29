
"""
Cliente del server mediador remoto (transcripción y traducción).

No depende de nada de ``core/transcription`` ni de ``core/translation``
a propósito — es una capa de transporte pura (descubrimiento, HTTP,
WebSocket). Quien traduce esto a la interfaz de un runner concreto es
``core/transcription/remote_whisper_runner.py`` (transcripción) y
``core/translation/remote_backend.py`` (traducción).

Requiere las librerías ``requests`` y ``websocket-client`` (ver
requirements.txt del proyecto).
"""
from __future__ import annotations

import json
import re
import threading
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

import requests
import websocket as ws_lib

DISCOVERY_MAGIC = b"AUDIOTOOLS_DISCOVER?"
DISCOVERY_PORT = 50505  # debe coincidir con config.UDP_DISCOVERY_PORT del mediador
# Por Wi-Fi los broadcast no se confirman ni se reenvían y muchos se pierden (medido: uno solo
# llegaba 1 de cada 10 veces; el mediador contesta en ~0,05 s cuando le llega). Por eso no se
# espera más, sino que se REENVÍA el aviso cada DISCOVERY_RESEND_INTERVAL hasta DISCOVERY_TIMEOUT.
DISCOVERY_TIMEOUT = 5.0
DISCOVERY_RESEND_INTERVAL = 0.3
DEFAULT_HTTP_TIMEOUT = 15.0
UPLOAD_SLOW_NOTICE_INTERVAL = 1200.0

# job_id y ws_path llegan en la respuesta del mediador y se pegan a URLs: solo se aceptan
# formas simples (las del mediador real: job_id hex, ws_path "/jobs/<id>/ws"). Así un
# ws_path como "@otro.host/x" no puede convertir "ws://IP:PORT" + ws_path en otro host.
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_WS_PATH = re.compile(r"(?:/[A-Za-z0-9_-]+)+")

class MediatorError(Exception):
    """Error genérico al hablar con el mediador."""


class MediatorBusyError(MediatorError):
    """El mediador respondió 409: ya hay un job en curso."""


class MediatorRejectedError(MediatorError):
    """El mediador rechazó la solicitud (config inválida, modelo no
    disponible, etc.) — 422 o 409 por motivos distintos a "ocupado"."""


class MediatorConnectionLost(MediatorError):
    """Se cortó la conexión con el mediador (red, mediador reiniciado...). A diferencia de un
    error que REPORTA el mediador (modelo que no carga, falla de generación), este sí vale la pena
    reintentarlo: es lo que distingue "reconectar" de "fallar"."""


class MediatorJobGone(MediatorError):
    """El mediador ya no tiene el job (terminó, venció su ventana de gracia o se reinició): no hay
    a qué reconectarse."""


@dataclass
class DiscoveredMediator:
    host: str
    port: int


# El último mediador encontrado en esta sesión de la app: cada búsqueda le pregunta también a él
# directo (unicast, que no se pierde como el broadcast). Si cambió de IP, lo encuentra el broadcast.
_last_found: DiscoveredMediator | None = None


def discover_mediator(timeout: float | None = None) -> DiscoveredMediator | None:
    """
    Manda el magic que espera el mediador por broadcast UDP (y directo al último mediador
    encontrado), reenviándolo cada DISCOVERY_RESEND_INTERVAL hasta que contesta o pasa `timeout`
    (por defecto DISCOVERY_TIMEOUT). Las respuestas que no son del mediador se ignoran y se sigue
    esperando. Devuelve ``None`` si no contesta a tiempo — eso es un estado normal (todavía no lo
    prendiste), no un error.
    """
    global _last_found
    total = DISCOVERY_TIMEOUT if timeout is None else timeout
    destinations = [("255.255.255.255", DISCOVERY_PORT)]
    if _last_found is not None:
        destinations.insert(0, (_last_found.host, DISCOVERY_PORT))

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    if hasattr(socket, "SIO_UDP_CONNRESET"):
        # Windows: si el último mediador ya no escucha, su "puerto inalcanzable" no debe cortar
        # la espera de las respuestas al broadcast.
        try:
            sock.ioctl(socket.SIO_UDP_CONNRESET, False)
        except (OSError, AttributeError, ValueError):
            pass
    deadline = time.monotonic() + total
    next_send = 0.0
    try:
        while True:
            now = time.monotonic()
            if now >= deadline:
                return None
            if now >= next_send:
                for dest in destinations:
                    try:
                        sock.sendto(DISCOVERY_MAGIC, dest)
                    except OSError:
                        pass  # sin red, o esa ruta no existe: se prueba en el próximo envío
                next_send = now + DISCOVERY_RESEND_INTERVAL
            wait = max(0.001, min(next_send, deadline) - time.monotonic())
            sock.settimeout(wait)
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                time.sleep(wait)  # p. ej. nada se pudo enviar todavía: sin esto, giraría en vacío
                continue
            found = _parse_discovery_reply(data, addr)
            if found is not None:
                _last_found = found
                return found
    finally:
        sock.close()


def _parse_discovery_reply(data: bytes, addr) -> DiscoveredMediator | None:
    try:
        payload = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None

    # Cualquier equipo de la red puede contestar al broadcast: lo que no tenga la forma
    # esperada se ignora (api._check_mediator promete no lanzar nunca).
    if not isinstance(payload, dict) or payload.get("service") != "audiotools-mediator":
        return None
    port = payload.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
        return None

    return DiscoveredMediator(host=addr[0], port=port)


class MediatorClient:
    """
    Habla con un mediador ya localizado (host/puerto conocidos, sea
    porque los guardaste de una vez anterior o porque acabás de
    correr ``discover_mediator``).
    """

    def __init__(
        self,
        host: str,
        port: int,
        http_timeout: float = DEFAULT_HTTP_TIMEOUT,
        ws_timeout: float | None = None,
    ):
        self.host = host
        self.port = port
        self._http_timeout = http_timeout
        # None = sin timeout — el WS puede quedar en silencio muchísimo
        # más de 15s (cargando un modelo grande, generando un bloque
        # largo, transcribiendo un archivo largo) sin que eso sea un
        # problema real.
        self._ws_timeout = ws_timeout
        self._ws: ws_lib.WebSocket | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _ws_url(self, ws_path) -> str:
        if not _is_ws_path(ws_path):
            raise MediatorError(f"El mediador devolvió una respuesta no válida (ws_path {ws_path!r}).")
        return f"ws://{self.host}:{self.port}{ws_path}"

    def _connect(self, ws_path, query: str = "") -> None:
        """Abre el WS. Un handshake rechazado (4404 → 403) es "el job ya no existe"; cualquier otro
        fallo de red, una conexión perdida (reintentable)."""
        url = self._ws_url(ws_path) + query
        try:
            self._ws = ws_lib.create_connection(url, timeout=self._ws_timeout)
        except ws_lib.WebSocketBadStatusException as exc:
            raise MediatorJobGone("El mediador ya no tiene ese trabajo (terminó o venció).") from exc
        except (OSError, ws_lib.WebSocketException) as exc:
            raise MediatorConnectionLost(f"No se pudo conectar con el mediador: {exc}") from exc

    def _recv(self, closed_message: str) -> dict:
        try:
            raw = self._ws.recv()
        except (OSError, ws_lib.WebSocketException) as exc:
            raise MediatorConnectionLost(f"{closed_message} ({exc})") from exc
        if not raw:
            raise MediatorConnectionLost(closed_message)
        return json.loads(raw)

    def _send(self, payload: dict) -> None:
        try:
            self._ws.send(json.dumps(payload))
        except (OSError, ws_lib.WebSocketException) as exc:
            raise MediatorConnectionLost(f"Se cortó la conexión con el mediador ({exc}).") from exc

    def _drop_ws(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
        self._ws = None

    # ── HTTP — transcripción ─────────────────────────────────────────

    def get_status(self) -> dict:
        """GET /status — {"state": "idle"|"loading"|"busy", "model": ..., "job_id": ...}"""
        r = requests.get(f"{self.base_url}/status", timeout=self._http_timeout)
        r.raise_for_status()
        return r.json()

    def get_available_models(self) -> list[str]:
        """GET /whisper_models"""
        r = requests.get(f"{self.base_url}/whisper_models", timeout=self._http_timeout)
        r.raise_for_status()
        return r.json()["models"]

    def create_job(self, job_config: dict, files_expected: int) -> dict:
        """
        POST /jobs. Devuelve {"job_id", "job_number", "ws_path"}.

        Lanza MediatorBusyError si el mediador está ocupado, o
        MediatorRejectedError si rechazó la config (modelo no
        disponible, valores inválidos, etc.).
        """
        payload = dict(job_config, files_expected=files_expected)
        r = requests.post(f"{self.base_url}/jobs", json=payload, timeout=self._http_timeout)
        return _handle_job_creation_response(r)

    def upload_file(
        self,
        job_id: str,
        file_path: Path,
        duration: float,
        on_slow: Callable[[float], None] | None = None,
        notice_interval: float = UPLOAD_SLOW_NOTICE_INTERVAL,
    ) -> dict:
        """POST /jobs/{job_id}/files — sube un archivo con su duración
        ya calculada del lado cliente.

        Sin timeout de envío/lectura: un archivo grande en una red
        lenta puede tardar mucho sin que eso sea un error real. Solo
        el connect tiene timeout (``self._http_timeout``) — si el
        mediador ni siquiera contesta el handshake, ahí sí fallamos
        rápido. Si la subida lleva más de ``notice_interval``
        segundos, se llama a ``on_slow(elapsed)`` una vez por
        intervalo (repite mientras siga en curso) para avisar sin
        cancelar nada.
        """
        url = f"{self.base_url}/jobs/{job_id}/files"
        file_path = Path(file_path)

        stop_event = threading.Event()
        watchdog_thread: threading.Thread | None = None

        if on_slow is not None:
            def _watchdog() -> None:
                elapsed = 0.0
                while not stop_event.wait(notice_interval):
                    elapsed += notice_interval
                    on_slow(elapsed)

            watchdog_thread = threading.Thread(target=_watchdog, daemon=True)
            watchdog_thread.start()

        try:
            with open(file_path, "rb") as fh:
                files = {"file": (file_path.name, fh, "application/octet-stream")}
                data = {"duration": str(duration)}
                r = requests.post(
                    url, files=files, data=data,
                    timeout=(self._http_timeout, None),  # connect corto, read/write sin límite
                )
        finally:
            stop_event.set()
            if watchdog_thread is not None:
                watchdog_thread.join(timeout=1.0)

        r.raise_for_status()
        return r.json()

    def reuse_file(self, job_id: str, sha256: str, filename: str, duration: float) -> dict | None:
        """POST /jobs/{job_id}/files/reuse — pide al mediador que use un audio que ya tiene en su
        caché (de un intento anterior que falló) en vez de subirlo otra vez. Devuelve lo mismo que
        upload_file, o None si no lo tiene (o si el mediador es de una versión sin caché)."""
        r = requests.post(
            f"{self.base_url}/jobs/{job_id}/files/reuse",
            json={"sha256": sha256, "filename": filename, "duration": duration},
            timeout=self._http_timeout,
        )
        if r.status_code in (404, 405):
            return None
        r.raise_for_status()
        return r.json()

    def cancel_job(self, job_id: str) -> None:
        """DELETE /jobs/{job_id} — suelta ESE job (no cualquiera, a diferencia de release_model):
        el mediador libera el modelo y guarda en caché los audios ya subidos. Best-effort: nunca
        lanza, porque se usa al cancelar o tras un fallo."""
        try:
            requests.delete(f"{self.base_url}/jobs/{job_id}", timeout=self._http_timeout)
        except Exception:
            pass

    def release_model(self) -> dict:
        """DELETE /model — liberación forzada, sin importar el estado
        ni el tipo de trabajo (transcripción o traducción)."""
        r = requests.delete(f"{self.base_url}/model", timeout=self._http_timeout)
        r.raise_for_status()
        return r.json()

    # ── WebSocket — transcripción ────────────────────────────────────

    def listen(
        self, ws_path: str, on_message: Callable[[dict], None], have: list[int] | None = None,
    ) -> None:
        """
        Se conecta al WS del job y llama a ``on_message(dict)`` por
        cada mensaje recibido, hasta que llegue un ``{"type": "done"}``
        o se corte la conexión: MediatorConnectionLost si se cortó (el
        job puede seguir vivo en el mediador; volver a llamar a listen()
        lo retoma) o MediatorJobGone si ya no existe. Guarda la conexión activa para que
        ``request_cancel()`` pueda usarla mientras esto está corriendo
        (normalmente desde otro thread).

        have: al RECONECTARSE, los file_index cuyo resultado ya se tiene (lista, aunque esté
        vacía): el mediador reenvía los que falten. None = primera conexión.

        Al recibir el "done" se le confirma al mediador ({"type": "ack"}): hasta entonces
        guarda el job, por si hay que volver a buscarlo. Si on_message lanza con el "done"
        (p. ej. porque faltan resultados), NO se confirma: el job sigue ahí para reconectar.
        """
        query = "" if have is None else "?have=" + ",".join(str(int(i)) for i in sorted(have))
        self._connect(ws_path, query)
        try:
            while True:
                message = self._recv("El mediador cerró la conexión antes de terminar el trabajo.")
                on_message(message)  # si lanza (p. ej. faltan resultados), no se confirma
                if message.get("type") == "done":
                    self.ack_done()
                    break
        finally:
            self._drop_ws()

    def ack_done(self) -> None:
        """Confirma que se recibió todo (ver listen). Best-effort, sobre la conexión activa."""
        if self._ws is not None:
            try:
                self._ws.send(json.dumps({"type": "ack"}))
            except Exception:
                pass

    def request_cancel(self) -> None:
        """Manda {"type": "cancel"} por el WS activo, si hay uno. Solo
        tiene sentido para transcripción (ver traducción más abajo:
        ahí cancelar es simplemente no mandar el siguiente "generate"
        y cerrar la sesión, no hay nada que interrumpir a mitad de
        camino del lado del mediador)."""
        if self._ws is not None:
            try:
                self._ws.send(json.dumps({"type": "cancel"}))
            except Exception:
                pass

    # ── HTTP — traducción ────────────────────────────────────────────

    def get_translation_models(self) -> list[str]:
        """GET /translation_models"""
        r = requests.get(f"{self.base_url}/translation_models", timeout=self._http_timeout)
        r.raise_for_status()
        return r.json()["models"]

    def create_translate_job(self, job_config: dict) -> dict:
        """
        POST /translate/jobs — {"model", "n_gpu_layers", "n_ctx"}.
        Devuelve {"job_id", "job_number", "ws_path"}. Mismos errores
        que create_job (MediatorBusyError/MediatorRejectedError).
        """
        r = requests.post(
            f"{self.base_url}/translate/jobs", json=job_config, timeout=self._http_timeout,
        )
        return _handle_job_creation_response(r)

    # ── WebSocket — traducción ───────────────────────────────────────
    #
    # A diferencia de transcripción (un job = subís archivos, el
    # mediador procesa todo solo y te va mandando resultados), acá el
    # mediador nunca corre un loop propio: cada bloque, título, o
    # nombre de archivo a traducir (y cada reintento) es UNA llamada
    # "generate" que dispara este cliente — el mediador solo ejecuta
    # esa llamada puntual contra el modelo y devuelve el streaming
    # crudo. Toda la lógica de bloques/reintentos/fallback sigue
    # viviendo en core/translation/model_manager.py, sin duplicarla acá
    # ni en el mediador.

    def open_translate_session(self, ws_path: str) -> dict | None:
        """
        Conecta el WS de una sesión de traducción y espera a que el
        mediador termine de cargar el modelo (bloqueante). Devuelve el
        snapshot de VRAM que reportó el mediador tras cargar (dict, o
        None si no pudo medirlo) — lo usa RemoteLlamaBackend para que
        las estadísticas de una corrida remota reflejen la GPU del
        mediador, no la de esta máquina.

        Lanza MediatorError si la carga falló o si el WS se cerró
        antes de estar listo.
        """
        self._connect(ws_path)
        while True:
            message = self._recv("El mediador cerró la conexión mientras cargaba el modelo.")
            mtype = message.get("type")
            if mtype == "ready":
                return message.get("vram")
            if mtype == "error":
                raise MediatorError(message.get("message", "Error desconocido al cargar el modelo."))
            # cualquier otro tipo (no debería llegar ninguno antes de
            # "ready"/"error") se ignora.

    def generate(
        self, system_prompt: str, user_message: str, temperature: float,
        progress: dict | None = None, max_tokens: int = -1,
    ) -> Iterator[dict]:
        """
        Manda {"type": "generate", ...} por la sesión ya abierta con
        open_translate_session(), y devuelve un generador de chunks
        con la MISMA forma que ``llama_cpp.Llama.create_chat_completion``
        en streaming — para que ``ModelManager._consume_stream`` (ver
        core/translation/model_manager.py) pueda leerlo exactamente
        igual que si el modelo estuviera cargado en este proceso, sin
        ningún caso especial para "es remoto".

        Bloqueante: se usa siempre desde el mismo thread donde corre
        la cola de traducción, y nunca hay dos generate() en vuelo al
        mismo tiempo sobre la misma sesión (ModelManager lo serializa
        con su lock, igual que hace con el modelo local).

        progress: opcional, qué se está traduciendo ({"label", "file", "files", "block",
        "blocks"}) — solo para la barra de progreso de la terminal del mediador; un mediador
        viejo lo ignora.

        max_tokens: tope de tokens de la respuesta; solo se manda si es positivo. Un mediador
        viejo lo ignora y genera sin tope, como antes.

        Un corte de conexión sale como MediatorConnectionLost (reintentable); un error que
        reporta el mediador, como MediatorError.
        """
        if self._ws is None:
            raise MediatorError("No hay una sesión de traducción abierta con el mediador.")

        payload = {
            "type": "generate",
            "system_prompt": system_prompt,
            "user_message": user_message,
            "temperature": temperature,
        }
        if progress:
            payload["progress"] = progress
        if max_tokens > 0:
            payload["max_tokens"] = max_tokens
        self._send(payload)

        while True:
            message = self._recv("El mediador cerró la conexión durante la generación.")
            mtype = message.get("type")
            if mtype == "delta":
                yield {"choices": [{"delta": {"content": message["text"]}}]}
            elif mtype == "result":
                return
            elif mtype == "error":
                raise MediatorError(
                    message.get("message", "Error desconocido del mediador durante la generación.")
                )
            # cualquier otro tipo desconocido se ignora, por las dudas.

    def close_translate_session(self) -> None:
        """
        Cierra ordenadamente la sesión de traducción: avisa al
        mediador ({"type": "close"}) para que libere el modelo de
        inmediato (sin esperar el timeout de zombie) y cierra el WS.
        No lanza excepción aunque el mediador ya se haya ido — cerrar
        una sesión debe poder llamarse siempre, incluso tras un error.
        """
        if self._ws is None:
            return
        try:
            self._ws.send(json.dumps({"type": "close"}))
        except Exception:
            pass
        try:
            self._ws.close()
        except Exception:
            pass
        self._ws = None


def _handle_job_creation_response(r: requests.Response) -> dict:
    if r.status_code == 409:
        detail = _safe_detail(r)
        if "ocupado" in detail.lower() or "en curso" in detail.lower():
            raise MediatorBusyError(detail)
        raise MediatorRejectedError(detail)
    if r.status_code == 422:
        raise MediatorRejectedError(_safe_detail(r))

    r.raise_for_status()
    job = r.json()
    if not isinstance(job, dict):
        raise MediatorError("El mediador devolvió una respuesta no válida al crear el job.")
    job_id, ws_path = job.get("job_id"), job.get("ws_path")
    if not (isinstance(job_id, str) and _JOB_ID.fullmatch(job_id)) or not _is_ws_path(ws_path):
        raise MediatorError(
            f"El mediador devolvió una respuesta no válida (job_id {job_id!r}, ws_path {ws_path!r})."
        )
    return job


def _is_ws_path(value) -> bool:
    return isinstance(value, str) and _WS_PATH.fullmatch(value) is not None


def _safe_detail(response: requests.Response) -> str:
    try:
        return str(response.json().get("detail", response.text))
    except ValueError:
        return response.text
