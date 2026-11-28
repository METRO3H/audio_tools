"""
Runner que habla con el mediador remoto en vez de cargar faster-whisper
en este mismo proceso.

Tiene el mismo contrato público que ``WhisperRunner``
(``core/transcription/whisper_runner.py``): ``run_sequential``,
``cancel``, ``unload``, con exactamente la misma firma de callbacks —
para que ``AudioToolsAPI.run_transcribe()`` pueda instanciar cualquiera
de los dos sin cambiar cómo arma los callbacks ni cómo escribe los
archivos de salida (``on_file_done`` sigue recibiendo objetos con
``.start``/``.end``/``.text``, ya sea que vengan de faster-whisper
local o del mediador).
"""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from typing import Callable

import requests

from core.jobs import describe_error
from core.network.mediator_client import (
    MediatorBusyError,
    MediatorClient,
    MediatorConnectionLost,
    MediatorError,
    MediatorJobGone,
    MediatorRejectedError,
)

# Esperas (s) antes de cada reconexión del WS: ~2 min en total, bien dentro de la ventana de gracia
# del mediador (15 min), que mientras tanto sigue transcribiendo.
RECONNECT_DELAYS: tuple[float, ...] = (2.0, 5.0, 10.0, 20.0, 30.0, 60.0)
# Esperas antes de reintentar una subida que se cortó.
UPLOAD_RETRY_DELAYS: tuple[float, ...] = (2.0, 5.0, 10.0, 20.0)


class SimpleSegment:
    """
    Envoltorio liviano para que un segmento que llegó como dict desde
    el mediador (``{"start":..., "end":..., "text":...}``) tenga los
    mismos atributos que un ``Segment`` real de faster-whisper — lo
    único que usan ``build_srt``/``build_vtt``/``build_txt`` en
    ``transcribe_action.py``.
    """

    __slots__ = ("start", "end", "text")

    def __init__(self, start: float, end: float, text: str):
        self.start = start
        self.end = end
        self.text = text


class RemoteWhisperRunner:
    """
    Un runner nuevo por corrida (igual que se instanciaría un
    ``WhisperRunner``), apuntando a un mediador ya localizado — el
    descubrimiento en sí no es responsabilidad de esta clase.
    """

    def __init__(
        self,
        host: str,
        port: int,
        reconnect_delays: tuple[float, ...] = RECONNECT_DELAYS,
        upload_retry_delays: tuple[float, ...] = UPLOAD_RETRY_DELAYS,
    ):
        self._client = MediatorClient(host, port)
        self._cancelled = False
        self.was_cancelled = False  # lo chequea api.py después de on_done
        self._reconnect_delays = reconnect_delays
        self._upload_retry_delays = upload_retry_delays
        # Cancelar corta las esperas entre reintentos.
        self._stop = threading.Event()

    # ── API pública — misma firma que WhisperRunner.run_sequential ──

    def run_sequential(
        self,
        configs: list,
        on_log: Callable[[str], None],
        on_done: Callable[[bool, list, str | None], None],
        on_progress: Callable[[float], None] | None = None,
        on_file_start: Callable[[int], None] | None = None,
        on_file_done: Callable[[int, list], None] | None = None,
    ) -> None:
        """
        `on_done(success, all_segments, error=None)`: `error` es el mensaje legible cuando el
        trabajo falla (None si terminó bien o se canceló).
        """
        self._cancelled = False
        self.was_cancelled = False
        self._stop.clear()
        thread = threading.Thread(
            target=self._run,
            args=(configs, on_log, on_done, on_progress, on_file_start, on_file_done),
            daemon=True,
        )
        thread.start()

    def cancel(self) -> None:
        self._cancelled = True
        self._stop.set()
        self._client.request_cancel()

    def unload(self) -> None:
        """
        No-op de este lado: el mediador libera su propio modelo apenas
        termina (o se cancela) el job — acá no hay nada cargado que
        descargar. Existe solo para que la interfaz calce con
        WhisperRunner.unload(), por si algo en api.py lo llama
        genéricamente sin saber qué runner tiene enfrente.
        """
        pass

    # ── internals ──────────────────────────────────────────────────

    def _run(
        self,
        configs: list,
        on_log: Callable,
        on_done: Callable,
        on_progress: Callable | None,
        on_file_start: Callable | None,
        on_file_done: Callable | None,
    ) -> None:
        all_segments: list[list] = []
        job: dict | None = None
        settled = False  # el mediador ya cerró el job (o nunca existió): no hace falta soltarlo

        def finish(*args) -> None:
            nonlocal settled
            if job is not None and not settled:
                # Cancelado o fallado a mitad: se suelta el job ANTES de avisar el fin, para no
                # dejar el mediador ocupado (quien espera el done —el pipeline— arranca enseguida
                # el paso siguiente). El mediador guarda lo subido en su caché para un reintento.
                self._client.cancel_job(job["job_id"])
            settled = True
            on_done(*args)

        try:
            cfg0 = configs[0]
            # model_size/device/compute_type/language/etc. son de nivel
            # de lote (todas las configs del batch comparten esto,
            # igual que asume hoy WhisperRunner.run_sequential local) —
            # lo que varía por archivo es input_file/total_duration.
            job_config = {
                "model_size": cfg0.model_size,
                "device": cfg0.device,
                "compute_type": cfg0.compute_type,
                "language": cfg0.language,
                "vad_filter": cfg0.vad_filter,
                "condition_on_previous_text": cfg0.condition_on_previous_text,
                "word_timestamps": cfg0.word_timestamps,
                "beam_size": cfg0.beam_size,
                "initial_prompt": cfg0.initial_prompt,
            }

            on_log(f"Conectando con el mediador en {self._client.host}:{self._client.port}...")
            try:
                job = self._client.create_job(job_config, files_expected=len(configs))
            except MediatorBusyError as exc:
                on_log(f"[error] El mediador está ocupado: {exc}")
                finish(False, [], f"El mediador está ocupado: {exc}")
                return
            except MediatorRejectedError as exc:
                on_log(f"[error] El mediador rechazó la solicitud: {exc}")
                finish(False, [], f"El mediador rechazó la solicitud: {exc}")
                return

            on_log(f"Job #{job['job_number']} aceptado, enviando archivos...")
            for cfg in configs:
                if self._cancelled:
                    break
                self._send_file(job["job_id"], cfg, on_log)

            if self._cancelled:
                # Canceló antes de que empezara a transcribir (o durante la última subida, cuando
                # ya arrancó): se suelta el job, que si no quedaría ocupando el mediador hasta que
                # venza su ventana de gracia. Lo subido queda en su caché para un reintento.
                self.was_cancelled = True
                finish(False, all_segments)
                return

            success = True
            last_error: str | None = None  # el último error que mandó el mediador
            received: set[int] = set()     # índices con resultado ya escrito
            reconnected = False

            def valid_index(value) -> bool:
                # file_index viene de la red: se usa para indexar las salidas del lote, así que
                # un -1, uno fuera de rango o uno repetido escribiría sobre el archivo equivocado.
                return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(configs)

            def protocol_error(value) -> None:
                nonlocal success, last_error
                last_error = f"El mediador envió un índice de archivo no válido ({value!r})."
                on_log(f"[error] {last_error}")
                success = False

            def handle_message(message: dict) -> None:
                nonlocal success, last_error
                msg_type = message.get("type")

                if msg_type == "log":
                    on_log(message["message"])
                elif msg_type == "file_start":
                    if on_file_start and valid_index(message.get("file_index")):
                        on_file_start(message["file_index"])
                elif msg_type == "progress":
                    # ojo: "file_progress" (0-1 del archivo actual), NO
                    # "value" (0-1 del lote) — es lo que espera
                    # on_progress, igual que WhisperRunner en local.
                    if on_progress:
                        on_progress(message["file_progress"])
                elif msg_type == "result":
                    index = message.get("file_index")
                    if reconnected and valid_index(index) and index in received:
                        return  # al reconectar, el mediador puede repetir uno que ya llegó
                    if not valid_index(index) or index in received:
                        protocol_error(index)
                        return
                    received.add(index)
                    segments = [SimpleSegment(**s) for s in message["segments"]]
                    all_segments.append(segments)
                    if on_file_done:
                        on_file_done(index, segments)
                elif msg_type == "error":
                    on_log(f"[error] {message['message']}")
                    last_error = str(message["message"])
                    success = False
                elif msg_type == "done":
                    if (message.get("success", False) and not message.get("cancelled", False)
                            and success and len(received) < len(configs)):
                        # Terminó bien pero falta algún resultado: se perdió en el corte. El job
                        # sigue en el mediador (no se confirma el done): se reconecta a buscarlo.
                        raise _MissingResults(len(configs) - len(received))
                    if not message.get("success", False):
                        success = False
                    if message.get("cancelled", False):
                        self.was_cancelled = True
                # "file_received" no tiene equivalente local — se ignora.

            attempt = 0
            while True:
                try:
                    if reconnected:
                        self._client.listen(job["ws_path"], handle_message, have=sorted(received))
                    else:
                        self._client.listen(job["ws_path"], handle_message)
                    settled = True  # recibió el done y lo confirmó
                    break
                except (MediatorConnectionLost, _MissingResults) as exc:
                    if self._cancelled:
                        break
                    if attempt >= len(self._reconnect_delays):
                        raise MediatorError(
                            f"Se perdió la conexión con el mediador y no se pudo retomar ({exc})."
                        ) from exc
                    delay = self._reconnect_delays[attempt]
                    attempt += 1
                    on_log(
                        f"[aviso] {exc} El mediador sigue con el trabajo: reconectando en {delay:.0f} s "
                        f"(intento {attempt}/{len(self._reconnect_delays)})..."
                    )
                    if self._stop.wait(delay):
                        break  # canceló mientras esperaba
                    reconnected = True
                except MediatorJobGone:
                    settled = True
                    raise

            if self._cancelled:
                # El usuario canceló y la conexión no se cortó (p. ej. durante la última subida,
                # cuando request_cancel() aún no tenía socket): sigue siendo una cancelación, y
                # api.py/job_cancelled() la leen de was_cancelled, no de esta variable local.
                self.was_cancelled = True
            ok = success and not self._cancelled
            cancelled = self.was_cancelled
            error = None if (ok or cancelled) else (last_error or "El mediador terminó sin completar la transcripción.")
            finish(ok, all_segments, error)

        except Exception as exc:  # MediatorError y cualquier otro: mismo criterio amplio que WhisperRunner
            if self._cancelled:
                # Cancelar corta la conexión: lo que salte después no es un fallo, es la cancelación.
                self.was_cancelled = True
                finish(False, all_segments, None)
                return
            on_log(f"[error] {exc}")
            # Un MediatorError ya trae un mensaje redactado; el resto, con el tipo de la excepción.
            finish(False, all_segments, str(exc) if isinstance(exc, MediatorError) else describe_error(exc))
        finally:
            if job is not None and not settled:
                # Cancelado o fallado a mitad: se suelta el job para no dejar el mediador ocupado
                # (y que guarde lo subido en su caché, para no subirlo otra vez al reintentar).
                self._client.cancel_job(job["job_id"])

    def _send_file(self, job_id: str, cfg, on_log: Callable) -> None:
        """
        Manda un audio al job: si el mediador ya lo tiene en su caché (de un intento anterior que
        falló) lo reutiliza; si no, lo sube, reintentando si se corta la red.
        """
        name = cfg.input_file.name
        sha256 = _file_sha256(cfg.input_file)
        try:
            reused = self._client.reuse_file(job_id, sha256, name, cfg.total_duration)
        except requests.RequestException:
            reused = None  # si falla la consulta, se sube y listo
        if reused is not None:
            on_log(f"{name}: ya estaba en el mediador de un intento anterior, no hace falta subirlo.")
            return

        attempt = 0
        while True:
            on_log(f"Subiendo {name}...")
            try:
                self._client.upload_file(
                    job_id, cfg.input_file, cfg.total_duration,
                    on_slow=lambda elapsed: on_log(
                        f"[aviso] Sigue subiendo {name} — "
                        f"lleva {elapsed / 60:.0f} min, esperando (puede ser normal en redes lentas)..."
                    ),
                )
                return
            except requests.HTTPError as exc:
                if exc.response is not None and exc.response.status_code == 404:
                    raise MediatorJobGone("El mediador ya no tiene el trabajo (¿se reinició?).") from exc
                raise
            except (requests.ConnectionError, requests.Timeout) as exc:
                if self._cancelled or attempt >= len(self._upload_retry_delays):
                    raise MediatorConnectionLost(f"No se pudo subir {name}: {exc}") from exc
                delay = self._upload_retry_delays[attempt]
                attempt += 1
                on_log(f"[aviso] Se cortó la subida de {name}; reintento {attempt} en {delay:.0f} s...")
                if self._stop.wait(delay):
                    return  # canceló: el llamador lo ve en self._cancelled


class _MissingResults(Exception):
    def __init__(self, missing: int):
        super().__init__(f"Faltan {missing} resultado(s) que se perdieron en un corte.")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
