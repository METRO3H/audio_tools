"""
Backend de ``ModelManager`` (ver core/translation/model_manager.py) que
habla con el mediador remoto en vez de cargar el GGUF en este proceso.

Capa fina entre ``MediatorClient`` (transporte puro — ver
core/network/mediator_client.py) y ``ModelManager`` (que arma bloques,
reintentos, contexto y fallback exactamente igual sin importar si el
backend es local o remoto): acá solo se traduce el ciclo de
carga/descarga/generación a las llamadas HTTP/WS del mediador. Ninguna
lógica de traducción vive en este archivo.

Mismo espíritu que ``core/transcription/remote_whisper_runner.py``
(que hace lo mismo para whisper), pero al nivel de "un backend
inyectable" en vez de "un runner completo", porque acá SÍ hay lógica
de reintentos que vale la pena no duplicar entre local y remoto (a
diferencia de transcribir, donde no hay retry/validación de por medio).

Reconexión: si la conexión se corta a mitad de una llamada (red, mediador reiniciado), se abre
una sesión nueva — el mediador vuelve a cargar el modelo — y se repite ESA MISMA llamada. El
mediador no guarda estado entre llamadas (cada "generate" lleva el prompt completo), así que
repetirla da lo mismo que si no se hubiera cortado. Lo ya generado de la llamada cortada se
descarta: el stream emite primero un chunk ``{"reset": True}`` (ver
``ModelManager._consume_stream``) y vuelve a empezar. Un error que REPORTA el mediador (el modelo
no carga, falla la generación) no se reintenta: repetirlo daría lo mismo.
"""
from __future__ import annotations

import threading
from typing import Callable

from core.hardware_info import VramSnapshot
from core.network.mediator_client import (
    MediatorBusyError,
    MediatorClient,
    MediatorConnectionLost,
    MediatorError,
)

# Esperas (segundos) antes de cada intento de reconexión: ~1 min en total antes de rendirse.
RECONNECT_DELAYS: tuple[float, ...] = (2.0, 5.0, 10.0, 20.0, 30.0)

MAX_RECONNECTS_PER_CALL = 3

# Chunk que avisa a _consume_stream que se descarta lo recibido de la llamada cortada.
RESET_CHUNK = {"reset": True}


class RemoteLlamaBackend:
    """Un backend nuevo por corrida (igual que se instanciaría un
    ``TranslateRunner``/``ChaptersTranslateRunner``/
    ``FilenameTranslateRunner`` local), apuntando a un mediador ya
    localizado — el descubrimiento en sí no es responsabilidad de esta
    clase (ver ``AudioToolsAPI.check_remote_translation_server`` en
    api.py, análogo a ``check_remote_server`` para transcripción)."""

    def __init__(
        self,
        host: str,
        port: int,
        on_log: Callable[[str], None] | None = None,
        reconnect_delays: tuple[float, ...] = RECONNECT_DELAYS,
        client: MediatorClient | None = None,
    ):
        self._client = client if client is not None else MediatorClient(host, port)
        self._on_log = on_log
        self._delays = reconnect_delays
        self._session_open = False
        self._model_key: tuple | None = None
        self._job_id: str | None = None
        self._vram: VramSnapshot | None = None
        self._progress: dict | None = None
        # Cancelar corta la espera entre reconexiones (si no, cancelar podría tardar ~1 min).
        self._stop = threading.Event()

    def _log(self, msg: str) -> None:
        if self._on_log:
            self._on_log(msg)

    def list_models(self) -> list[str]:
        return self._client.get_translation_models()

    def load(self, model: str, n_gpu_layers: int, n_ctx: int) -> None:
        key = (model, n_gpu_layers, n_ctx)
        if self._session_open and self._model_key == key:
            return
        if self._session_open:
            self.unload()
        self._stop.clear()
        self._open(key)

    def _open(self, key: tuple) -> None:
        model, n_gpu_layers, n_ctx = key
        job = self._client.create_translate_job({
            "model": model, "n_gpu_layers": n_gpu_layers, "n_ctx": n_ctx,
        })
        self._job_id = job["job_id"]
        vram_dict = self._client.open_translate_session(job["ws_path"])
        self._session_open = True
        self._model_key = key
        self._vram = VramSnapshot(**vram_dict) if vram_dict else None

    def unload(self) -> None:
        if self._session_open:
            self._client.close_translate_session()
        self._session_open = False
        self._model_key = None
        self._job_id = None
        self._vram = None

    def cancel(self) -> None:
        """Interrumpe una espera de reconexión en curso (la llamada termina con el error)."""
        self._stop.set()

    def is_loaded(self) -> bool:
        return self._session_open

    def get_vram_snapshot(self) -> VramSnapshot | None:
        """Lo que reportó el MEDIADOR al cargar (ver
        open_translate_session) — nunca la GPU de esta máquina, que ni
        siquiera hace falta que tenga una."""
        return self._vram

    def set_progress(self, progress: dict | None) -> None:
        """Qué se está traduciendo ahora: viaja con cada "generate" para la barra del mediador."""
        self._progress = dict(progress) if progress else None

    # ── Reconexión ───────────────────────────────────────────────────────

    def _reconnect(self, cause: Exception) -> None:
        """
        Abre una sesión nueva con la misma configuración. Lanza la última excepción si no lo
        logra tras todos los intentos (o si se canceló mientras esperaba).
        """
        key = self._model_key
        old_job = self._job_id
        self._client.close_translate_session()  # el socket viejo ya no sirve
        self._session_open = False
        last: Exception = cause
        for attempt, delay in enumerate(self._delays, start=1):
            self._log(
                f"[aviso] Se perdió la conexión con el mediador ({cause}). "
                f"Reintento {attempt}/{len(self._delays)} en {delay:.0f} s..."
            )
            if self._stop.wait(delay):
                raise last
            try:
                self._release_stale(old_job)
                self._open(key)
                self._log("Reconectado con el mediador: se repite la llamada interrumpida.")
                return
            except (MediatorConnectionLost, MediatorBusyError, OSError) as exc:
                last = exc
            except MediatorError:
                raise  # el mediador contestó y rechazó: reintentar no cambia nada
            except Exception as exc:  # noqa: BLE001 - requests.ConnectionError y similares
                last = exc
        raise last

    def _release_stale(self, old_job: str | None) -> None:
        """
        Si el mediador todavía no notó que la sesión vieja murió, sigue "ocupado" con ELLA — y
        es nuestra, así que se puede soltar. Nunca toca un job de otro.
        """
        if old_job is None:
            return
        try:
            status = self._client.get_status()
        except Exception:  # noqa: BLE001 - si no contesta, _open() fallará y se reintenta
            return
        if status.get("job_id") == old_job:
            self._client.release_model()

    # ── Generación ───────────────────────────────────────────────────────

    def create_chat_completion(self, messages, temperature, max_tokens=-1, stream=True):
        # messages ya viene armado por ModelManager exactamente igual
        # que para el backend local — incluyendo el sufijo /no_think en
        # el mensaje de usuario (ver ModelManager._NO_THINK_SUFFIX) —
        # así que acá alcanza con extraer system/user y mandarlos tal
        # cual; el mediador no aplica ningún default ni post-proceso
        # propio.
        system_prompt = messages[0]["content"]
        user_message = messages[1]["content"]
        return self._stream_with_reconnect(system_prompt, user_message, temperature, max_tokens)

    def _stream_with_reconnect(self, system_prompt, user_message, temperature, max_tokens=-1):
        reconnects = 0
        while True:
            if reconnects:
                yield RESET_CHUNK
            try:
                yield from self._client.generate(
                    system_prompt, user_message, temperature, progress=self._progress,
                    max_tokens=max_tokens,
                )
                return
            except MediatorConnectionLost as exc:
                # Una conexión que se corta una y otra vez en la MISMA llamada no se arregla sola.
                if reconnects >= MAX_RECONNECTS_PER_CALL:
                    raise
                self._reconnect(exc)
                reconnects += 1
