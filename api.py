"""
api.py
------
Clase expuesta a pywebview como window.pywebview.api.*

Cada método público es llamable desde el frontend JS.
Los eventos de progreso se emiten de vuelta al frontend via
window.evaluate_js(), disparando CustomEvents que Svelte escucha.

Convención de eventos JS:
    audiotools:start             { detail: { job_id: str, tool: str, total: int } }
    audiotools:log               { detail: { message: str } }
    audiotools:progress          { detail: { value: float } }
    audiotools:file              { detail: { index: int, done: bool, started_at?: float, elapsed?: float, job_id?: str } }
    audiotools:done              { detail: { success: bool, elapsed?: float, cancelled?: bool, error?: str } }
    audiotools:translation:stats   { detail: { run_id: int|null, ...RunStats } } — una vez, al terminar
    audiotools:translation:block_stream  { detail: { file_index: int, text: str } }
    audiotools:translation:block_input   { detail: { file_index: int, text: str } }
    audiotools:translation:system_prompt { detail: { text: str, sections: {base_prompt, glossary, work_info, title} } }

Las tools migradas al contrato de core/jobs.py (hoy: merge, diverge,
audio_to_video, transcribe, translate —.srt—) reciben un objeto de opciones
con job_id y target ({"mode": "local"} | {"mode": "remote", host, port}),
emiten audiotools:start y agregan job_id a log/progress/done. Cualquier
fallo lo reportan como done{success:false, error} y no como excepción. Las
demás tools (translate chapters/filenames) siguen con el protocolo
anterior — remote_host/remote_port como parámetros sueltos, sin job_id —
hasta que se migren.

Los campos started_at/elapsed en audiotools:file y elapsed en audiotools:done
son opcionales — hoy solo los manda run_translate() (.srt). started_at es un
timestamp epoch (segundos) que manda el backend al arrancar un archivo, para
que el frontend arme un contador en vivo sin pedirle nada mas al backend;
elapsed es el tiempo final medido por el propio backend (mas preciso que
calcularlo en JS).

Las tres tools de traduccion (.srt, chapters, filenames) cargan y corren el
modelo en el mediador de la LAN en vez de esta PC cuando se les pide modo
remoto (.srt vía `target`; chapters/filenames aún vía remote_host/remote_port
sueltos). Arma bloques, reintentos, contexto y el fallback offline siguen
corriendo en este proceso sin importar el modo — lo unico que cambia es
donde se ejecuta cada llamada puntual al modelo (ver
core/translation/remote_backend.py). Por eso los eventos que emite cada
tool son EXACTAMENTE los mismos en local y en remoto.
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path
import os
import subprocess
import threading
import time

import webview

import config
from core.actions.merge_audio import MergeAudioAction, resolve_merge
from core.actions.diverge_audio import DivergeAudioAction, find_diverge_source, resolve_diverge
from core.actions.audio_to_video import AudioToVideoAction, resolve_audio_to_video
from core.actions.optimize_image import OptimizeImageRunner, resolve_optimize_image
from core.actions.embed_subtitles import (
    SUBTITLE_EXTS,
    EmbedSubtitlesAction,
    pair_by_stem,
    remove_temps,
    resolve_embed_subtitles,
)
from core.transcription import options as whisper_options
from core.transcription.job import resolve_transcribe, run_transcription
from core.transcription.transcribe_action import TranscribeAction
from core.transcription.whisper_runner import WhisperRunner
from core.ffmpeg_runner import FFmpegRunner
from core import formats, video_encoding
from core.ui_state import UiStateStore
from core.jobs import (
    JobEvents,
    describe_error,
    job_cancelled,
    job_errors,
    job_id_from,
    run_ffmpeg_commands,
    run_ffmpeg_prepared,
    run_ffmpeg_single,
)
from core.media_info import get_duration, get_chapters, has_subtitle_stream
from core.models import (
    MergeOptions,
    DivergeOptions,
    AudioToVideoOptions,
    OptimizeImageOptions,
    EmbedSubtitlesOptions,
    TranscribeOptions,
    TranslateOptions,
    ChaptersOptions,
    FilenamesOptions,
)
from pathlib import Path
from core.translation.runner import TranslateRunner
from core.translation.chapters_runner import ChaptersTranslateRunner
from core.translation.filenames_runner import FilenameTranslateRunner
from core.translation.job import (
    resolve_translate,
    run_translate_job,
    resolve_translate_chapters,
    run_translate_chapters_job,
    run_translate_filenames_job,
)
from core.translation.chapters_action import ChaptersAction
from core.translation import prompts as translation_prompts
from core.pipeline import notify as pipeline_notify
from core.pipeline.defaults import asmr_template
from core.pipeline.model import SCHEMA_VERSION as PIPELINE_SCHEMA_VERSION, parse_template
from core.pipeline.registry import REMOTE_TOOLS, TOOL_PORTS, TOOLS as PIPELINE_TOOLS
from core.pipeline.runner import PipelineRunner, new_run_id
from core.pipeline.store import PipelineStore
from core.pipeline.validate import has_errors, preview as pipeline_preview, static_issues

from util.image_optimizer import optimize_image, SUPPORTED_EXTS

# — Constantes compartidas —————————————————————————————————————————————————
_AUDIO_EXTS = formats.extensions("audio")
_VIDEO_EXTS = formats.extensions("video")

# — Helpers —————————————————————————————————————————————————————————————————


def _emit(window: webview.Window, event: str, detail: dict) -> None:
    """Emite un CustomEvent al frontend desde cualquier hilo."""
    payload = json.dumps(detail)
    js = (
        f"window.dispatchEvent("
        f"new CustomEvent('{event}', {{ detail: {payload} }})"
        f");"
    )
    window.evaluate_js(js)


def _paths(raw: list[str]) -> list[Path]:
    return [Path(p) for p in raw]


def _check_mediator(get_models) -> dict:
    """
    Descubre el mediador en la red (discovery UDP) y, si lo encuentra, pregunta su estado y la
    lista de modelos que `get_models(client)` decida pedirle (whisper o .gguf, según quién
    llame). Nunca lanza excepción: cualquier problema de red o de protocolo se traduce en
    {"found": False}. Común a check_remote_server() y check_remote_translation_server(): el
    mediador solo soporta un job a la vez sea cual sea el tipo, así que "ocupado" (status.state)
    significa lo mismo para las dos.
    """
    from core.network.mediator_client import MediatorClient, discover_mediator

    found = discover_mediator()
    if found is None:
        return {"found": False}

    try:
        client = MediatorClient(found.host, found.port)
        status = client.get_status()
        models = get_models(client)
    except Exception:
        return {"found": False}

    return {
        "found": True,
        "host": found.host,
        "port": found.port,
        "state": status["state"],
        "busy_model": status["model"],
        "models": models,
    }


# — Pipeline: adaptador sobre la API pública de las tools ——————————————————————


class _PipelineHost:
    """
    Lo que core/pipeline/runner.py necesita de la app (ver runner.ToolHost), resuelto con los
    MISMOS métodos públicos que usa el frontend: el pipeline no conoce las tools por dentro.
    """

    def __init__(self, api: "AudioToolsAPI"):
        self._api = api

    def plan(self, tool_id: str, options: dict) -> dict:
        return getattr(self._api, PIPELINE_TOOLS[tool_id].plan_method)(options)

    def run(self, tool_id: str, options: dict) -> None:
        getattr(self._api, PIPELINE_TOOLS[tool_id].run_method)(options)

    def cancel_tools(self) -> None:
        self._api._cancel_tools()

    def observe(self, fn):
        return self._api._add_event_observer(fn)

    def duration(self, path) -> float:
        return get_duration(config.FFPROBE_BIN, Path(path))

    def has_subtitles(self, path) -> bool:
        return has_subtitle_stream(config.FFPROBE_BIN, Path(path))

    def translation_assets(self, language: str, kind: str = "srt") -> tuple[str, str]:
        return (
            translation_prompts.get_translation_prompt(language, kind),
            translation_prompts.get_glossary(language),
        )

    def detect_language(self, text: str) -> str | None:
        from core.lang_detect import detect_language
        return detect_language(text)

    def apply_renames(self, pairs: list[tuple[str, str]]) -> dict:
        return self._api.apply_filename_renames([[old, new] for old, new in pairs])

    def best_encoder(self) -> str:
        available = self._api._encoder_probe.available()
        return next((e for e in video_encoding.ENCODER_PRIORITY if available.get(e)), "cpu")

    # Si el mediador está ocupado, cuántas veces y cada cuánto se vuelve a mirar antes de dar el paso
    # por fallido: al terminar un paso remoto el mediador tarda un instante en soltar el job.
    BUSY_RETRIES = 5
    BUSY_RETRY_SECONDS = 2.0
    _sleep = staticmethod(time.sleep)

    def remote_target(self, kind: str) -> dict:
        check = self._api.check_remote_server if kind == "whisper" else self._api.check_remote_translation_server
        found = check()
        for _ in range(self.BUSY_RETRIES):
            if not found.get("found") or found.get("state") not in ("busy", "loading"):
                break
            self._sleep(self.BUSY_RETRY_SECONDS)
            found = check()
        if not found.get("found"):
            raise ValueError("No se encontró el server mediador en la red. ¿Está prendido?")
        if found.get("state") in ("busy", "loading"):
            raise ValueError(
                f"El mediador está ocupado (modelo: {found.get('busy_model') or 'desconocido'})."
            )
        return {"mode": "remote", "host": found["host"], "port": found["port"]}

    def emit(self, event: str, detail: dict) -> None:
        self._api._dispatch(event, detail)

    def alert(self) -> None:
        title = getattr(self._api._window, "title", None) or "Audio Tools"
        pipeline_notify.flash_and_beep(pipeline_notify.find_window(title))


def _parse_pipeline(template) -> "object":
    return parse_template(template, TOOL_PORTS, REMOTE_TOOLS)


# — API —————————————————————————————————————————————————————————————————————


class AudioToolsAPI:
    """
    Instancia única compartida con pywebview.
    Todos los métodos públicos son accesibles desde JS.
    """

    def __init__(self) -> None:
        self._window: webview.Window | None = None
        self._ffmpeg = FFmpegRunner(config.FFMPEG_BIN)
        self._whisper = WhisperRunner()
        self._translate_runner = TranslateRunner()
        self._chapters_runner = ChaptersTranslateRunner()
        self._filenames_runner = FilenameTranslateRunner()
        self._image_runner = OptimizeImageRunner()
        # RemoteWhisperRunner, o TranslateRunner/ChaptersTranslateRunner/
        # FilenameTranslateRunner con un RemoteLlamaBackend, en curso —
        # nunca más de uno a la vez (todas las tools son mutuamente
        # excluyentes en esta ventana), así que un solo slot alcanza.
        self._active_remote_runner = None
        self._encoder_probe = video_encoding.EncoderProbe(config.FFMPEG_BIN)
        self._ui_state = UiStateStore(config.UI_STATE_FILE)
        # Observadores de los eventos que se emiten al frontend (ver _dispatch). Hoy: el Pipeline,
        # que espera el `done` de cada paso. Las tools no saben que existen.
        self._observers: list = []
        self._observers_lock = threading.Lock()
        self._pipeline_store = PipelineStore(config.PIPELINES_DIR)
        self._pipeline = PipelineRunner(_PipelineHost(self), self._pipeline_store)

    # — Despacho de eventos ———————————————————————————————————————————————————

    def _dispatch(self, event: str, detail: dict) -> None:
        """
        Emite un evento al frontend y se lo pasa a los observadores. Un observador que falla no
        impide que el evento llegue a la ventana ni a los demás observadores.
        """
        if self._window is not None:
            _emit(self._window, event, detail)
        with self._observers_lock:
            observers = list(self._observers)
        for observer in observers:
            try:
                observer(event, detail)
            except Exception:  # noqa: BLE001 - un observador roto no debe cortar los eventos
                pass

    def _add_event_observer(self, observer) -> callable:
        """Registra `observer(event, detail)`; devuelve la función que lo quita."""
        with self._observers_lock:
            self._observers.append(observer)

        def remove() -> None:
            with self._observers_lock:
                if observer in self._observers:
                    self._observers.remove(observer)

        return remove

    def set_window(self, window: webview.Window) -> None:
        """Llamado desde main.py una vez que la ventana está lista."""
        self._window = window

    # — Utilidades ———————————————————————————————————————————————————————————

    def get_config(self) -> dict:
        """Devuelve la configuración base al frontend."""
        return {
            "default_base_folder": str(config.DEFAULT_BASE_FOLDER),
            "media_extensions": {
                "audio": sorted(_AUDIO_EXTS),
                "video": sorted(_VIDEO_EXTS),
            },
            "output_formats": formats.as_config(),
            "video_encoding": video_encoding.as_config(),
            "transcription": whisper_options.as_config(config.TRANSCRIBE_INITIAL_PROMPT),
        }

    def get_ui_state(self) -> dict:
        """Las preferencias de la interfaz guardadas (opciones de cada tool), por clave."""
        return self._ui_state.load()

    def save_ui_state(self, key: str, value: dict, seq: int | None = None) -> bool:
        """
        Guarda las preferencias de una tool. `seq` crece con cada guardado del frontend: uno que
        llegue tarde se descarta (devuelve False). Una clave o valor inválido lanza ValueError.
        """
        return self._ui_state.save(key, value, seq)

    def get_duration(self, file_path: str) -> float:
        """Devuelve la duración en segundos de un archivo de audio/video."""
        return get_duration(config.FFPROBE_BIN, Path(file_path))

    def cancel(self) -> None:
        """
        Cancela la operación en curso (y el pipeline, si hay uno corriendo). Usa kill() como
        fallback en Windows.
        """
        if self._pipeline.running:
            self._pipeline.cancel()  # también cancela el job del paso en curso
            return
        self._cancel_tools()

    def _cancel_tools(self) -> None:
        """Cancela el job de la tool en curso, sin tocar el pipeline."""
        self._ffmpeg.cancel()
        self._whisper.cancel()
        self._translate_runner.cancel()
        self._chapters_runner.cancel()
        self._filenames_runner.cancel()
        self._image_runner.cancel()
        if self._active_remote_runner is not None:
            self._active_remote_runner.cancel()

        # Fallback: si el proceso sigue vivo tras terminate(), lo mata
        if sys.platform == "win32":
            proc = getattr(self._ffmpeg, '_process', None)
            if proc and proc.poll() is None:
                proc.kill()

    def _unload_all_translation_models(self, except_: str | None = None) -> None:
        """
        Coordinación de VRAM entre los 3 traductores LLM (srt/chapters/
        filenames), cada uno con su propio ModelManager/proceso. 'except_'
        deja cargado el que está por arrancar; el resto se descarga.

        Solo tiene sentido llamarla cuando la tool que está por arrancar
        va a cargar su modelo EN ESTA MISMA MÁQUINA — si va a correr
        contra un mediador remoto, no compite por esta VRAM local (ver
        run_translate/run_translate_chapters/run_translate_filenames_preview,
        que la saltan por completo en modo remoto, igual que ya hace
        run_transcribe con self._whisper.unload()).
        """
        if except_ != "srt":
            self._translate_runner.unload()
        if except_ != "chapters":
            self._chapters_runner.unload()
        if except_ != "filenames":
            self._filenames_runner.unload()

    # — Merge —————————————————————————————————————————————————————————————————

    def plan_merge(self, options: dict) -> dict:
        """
        Qué va a producir un merge, sin ejecutarlo: ruta de salida, lista efectiva
        de archivos (ya sin el merge anterior, si estaba entre las entradas), sus
        duraciones y los capítulos. Es la misma planificación que usa run_merge.

        Opciones (claves snake_case; ver core/models.py::MergeOptions): las mismas
        que run_merge, sin job_id. Conviene enviar `durations` (ya conocidas por el
        frontend) para no lanzar ffprobe en cada consulta.

        Nunca lanza: devuelve {"error": "mensaje"} si algo falla; si todo va bien,
            {
              "output_path": str, "output_name": str,
              "files": [{index, name, path, duration, start, end}, ...],
              "excluded": [str, ...],
              "total_duration": float,
              "chapters": [{index, title, start, end}, ...]
            }
        No crea carpetas ni escribe nada.
        """
        try:
            opts = MergeOptions.from_dict(options)
            inputs = resolve_merge(opts, lambda path: get_duration(config.FFPROBE_BIN, path))
            return MergeAudioAction().plan(inputs.config, inputs.durations).to_dict()
        except Exception as exc:  # noqa: BLE001 - el frontend solo necesita el mensaje
            return {"error": describe_error(exc)}

    def run_merge(self, options: dict) -> None:
        """
        Une varios archivos en uno, con un capítulo por archivo de origen. Retorna
        de inmediato: el avance llega por los eventos audiotools:start/log/progress/
        done (todos con job_id). Cualquier error llega como audiotools:done con
        success=false y error, nunca como excepción.

        Si lo único que falla es la incrustación de capítulos, el job termina con
        éxito y `done` trae un `warning`.

        Opciones (claves snake_case): ver core/models.py::MergeOptions, más job_id
        (generado por el frontend). La salida se escribe junto al primer archivo.
        """
        events = JobEvents(
            lambda event, detail: self._dispatch(event, detail),
            tool="merge",
            job_id=job_id_from(options),
        )
        with job_errors(events):
            opts = MergeOptions.from_dict(options)
            inputs = resolve_merge(opts, lambda path: get_duration(config.FFPROBE_BIN, path))
            action = MergeAudioAction()
            plan = action.plan(inputs.config, inputs.durations)

            if plan.excluded:
                events.log(
                    f"[AVISO] Se excluyó el archivo merged anterior de los inputs ({len(plan.excluded)} archivo(s))."
                )

            workdir = Path(tempfile.mkdtemp(prefix="audiotools_merge_"))
            try:
                command = action.build_command(plan, workdir)
                run_ffmpeg_single(
                    self._ffmpeg,
                    command,
                    events,
                    item_durations=[f.duration for f in plan.files],
                    finalize=lambda success: action.finalize(
                        plan, success, config.FFMPEG_BIN, workdir,
                        probe_duration=lambda path: get_duration(config.FFPROBE_BIN, path),
                    ),
                )
            except BaseException:
                shutil.rmtree(workdir, ignore_errors=True)  # el job no llegó a arrancar
                raise

    # — Diverge ———————————————————————————————————————————————————————————————

    def plan_diverge(self, options: dict) -> dict:
        """
        Qué va a producir un diverge, sin ejecutarlo: nombres, rutas y duraciones
        de cada segmento. Es la misma planificación que usa run_diverge, así que
        lo que se muestra es exactamente lo que se ejecutará.

        Recibe las mismas opciones que run_diverge (ver DivergeOptions). Conviene
        enviar duration_seconds (ya conocida por el frontend) para no lanzar
        ffprobe en cada consulta.

        Nunca lanza: devuelve {"error": "mensaje"} si algo falla; si todo va bien,
            {
              "output_dir": str,
              "segments": [{index, name, start, end, duration, output}, ...]
            }
        No crea carpetas ni escribe nada.
        """
        try:
            opts = DivergeOptions.from_dict(options)
            inputs = resolve_diverge(opts, *self._diverge_probes())
            return DivergeAudioAction().plan(
                inputs.config, inputs.duration, inputs.chapters
            ).to_dict()
        except Exception as exc:  # noqa: BLE001 - el frontend solo necesita el mensaje
            return {"error": describe_error(exc)}

    def run_diverge(self, options: dict) -> None:
        """
        Divide un archivo en segmentos. Retorna de inmediato: el avance llega
        por los eventos audiotools:start/log/progress/done (todos con job_id).
        Cualquier error (opciones inválidas, archivo ilegible...) llega como
        audiotools:done con success=false y error, nunca como excepción.

        Opciones (claves snake_case): las mismas que plan_diverge, más job_id
        (generado por el frontend). Ver core/models.py::DivergeOptions.
        El run lee la duración del archivo y, en modo "chapters", los capítulos.
        """
        events = JobEvents(
            lambda event, detail: self._dispatch(event, detail),
            tool="diverge",
            job_id=job_id_from(options),
        )
        with job_errors(events):
            opts = DivergeOptions.from_dict(options)
            inputs = resolve_diverge(opts, *self._diverge_probes())
            commands = DivergeAudioAction().build_commands(
                inputs.config, inputs.duration, inputs.chapters
            )
            run_ffmpeg_commands(self._ffmpeg, commands, events)

    @staticmethod
    def _diverge_probes():
        """Sondas de ffprobe (duración y capítulos) para resolve_diverge."""
        return (
            lambda path: get_duration(config.FFPROBE_BIN, path),
            lambda path: get_chapters(config.FFPROBE_BIN, path),
        )

    # — Audio to Video ——————————————————————————————————————————————————————

    def plan_audio_to_video(self, options: dict) -> dict:
        """
        Qué va a producir Audio→Video, sin ejecutarlo: carpeta de salida y, por cada
        audio, su duración y el video que se escribirá (y si ya existe y se sobrescribirá).
        Es la misma planificación que usa run_audio_to_video.

        Opciones (claves snake_case; ver core/models.py::AudioToVideoOptions): las mismas
        que run_audio_to_video, sin job_id. Conviene enviar `durations` (ya conocidas por
        el frontend) para no lanzar ffprobe en cada consulta.

        Nunca lanza: devuelve {"error": "mensaje"} si algo falla (opciones inválidas,
        carpeta base inexistente, dos audios con el mismo nombre...); si todo va bien,
            {
              "output_dir": str,
              "files": [{index, name, path, duration, output, output_name, exists}, ...],
              "total_duration": float
            }
        No crea carpetas ni escribe nada.
        """
        try:
            opts = AudioToVideoOptions.from_dict(options)
            inputs = resolve_audio_to_video(opts, lambda path: get_duration(config.FFPROBE_BIN, path))
            return AudioToVideoAction().plan(inputs.config, inputs.durations).to_dict()
        except Exception as exc:  # noqa: BLE001 - el frontend solo necesita el mensaje
            return {"error": describe_error(exc)}

    def run_audio_to_video(self, options: dict) -> None:
        """
        Convierte cada audio en un video (<base_folder>/videos/<nombre>.mp4). Retorna de
        inmediato: el avance llega por los eventos audiotools:start/log/progress/done
        (todos con job_id). Cualquier error llega como audiotools:done con success=false
        y error, nunca como excepción.

        Opciones (claves snake_case): las mismas que plan_audio_to_video, más job_id
        (generado por el frontend). Ver core/models.py::AudioToVideoOptions.
        """
        events = JobEvents(
            lambda event, detail: self._dispatch(event, detail),
            tool="audio_to_video",
            job_id=job_id_from(options),
        )
        with job_errors(events):
            opts = AudioToVideoOptions.from_dict(options)
            inputs = resolve_audio_to_video(opts, lambda path: get_duration(config.FFPROBE_BIN, path))
            action = AudioToVideoAction()
            plan = action.plan(inputs.config, inputs.durations)
            plan.output_dir.mkdir(parents=True, exist_ok=True)
            if not inputs.config.slideshow:
                run_ffmpeg_commands(self._ffmpeg, action.build_commands(inputs.config, plan), events)
                return
            # Slideshow: un clip corto en loop (en una carpeta temporal) que se repite en cada video.
            workdir = Path(tempfile.mkdtemp(prefix="audiotools_slideshow_"))
            try:
                prepare, commands = action.build_slideshow(inputs.config, plan, workdir)
                run_ffmpeg_prepared(
                    self._ffmpeg, prepare, commands, events,
                    cleanup=lambda: shutil.rmtree(workdir, ignore_errors=True),
                )
            except BaseException:
                shutil.rmtree(workdir, ignore_errors=True)  # el job no llegó a arrancar
                raise

    # — Optimizar imagen ————————————————————————————————————————————————————

    def plan_optimize_image(self, options: dict) -> dict:
        """
        Qué va a hacer Optimizar imagen, sin ejecutarlo: por cada imagen, su peso, si se usa tal
        cual (ya cumple el límite), si se reutiliza un _opt.jpg existente o si se genera uno (y si
        se sobrescribirá). Es la misma planificación que usa run_optimize_image.

        Opciones (claves snake_case; ver core/models.py::OptimizeImageOptions): las mismas que
        run_optimize_image, sin job_id.

        Nunca lanza: devuelve {"error": "mensaje"} si algo falla; si todo va bien,
            {"max_bytes": int, "to_optimize": int,
             "files": [{index, name, path, size_bytes, action, output, output_name, exists}, ...]}
        No escribe nada.
        """
        try:
            return resolve_optimize_image(OptimizeImageOptions.from_dict(options)).to_dict()
        except Exception as exc:  # noqa: BLE001 - el frontend solo necesita el mensaje
            return {"error": describe_error(exc)}

    def run_optimize_image(self, options: dict) -> None:
        """
        Optimiza cada imagen ('<nombre>_opt.jpg' junto al original). Retorna de inmediato: el
        avance llega por los eventos audiotools:start/log/progress/done (todos con job_id).
        Cualquier error llega como audiotools:done con success=false y error, nunca como
        excepción. Si alguna imagen no baja del límite, el job termina bien con un `warning`.

        Opciones: ver plan_optimize_image, más job_id (generado por el frontend).
        """
        events = JobEvents(
            lambda event, detail: self._dispatch(event, detail),
            tool="optimize_image",
            job_id=job_id_from(options),
        )
        with job_errors(events):
            plan = resolve_optimize_image(OptimizeImageOptions.from_dict(options))
            self._image_runner.run(plan, events)

    # — Incrustar subtítulos ———————————————————————————————————————————————

    def scan_embed_subtitles(self, base_folder: str, subtitle_subfolder: str = "english") -> dict:
        """
        Empareja los videos de base_folder/videos con los subtítulos de
        base_folder/transcriptions/<subtitle_subfolder> por nombre (sin extensión). No escribe nada.
        Retorna { pairs: [{video, subtitle}], unmatched_videos, unmatched_subtitles, error }.
        """
        base = Path(base_folder)
        videos_dir = base / "videos"
        subs_dir = base / "transcriptions" / (subtitle_subfolder or "english")
        empty = {"pairs": [], "unmatched_videos": [], "unmatched_subtitles": []}
        if not videos_dir.is_dir():
            return {**empty, "error": "No existe la carpeta ./videos"}
        if not subs_dir.is_dir():
            return {**empty, "error": f"No existe la carpeta ./transcriptions/{subs_dir.name}"}

        videos = sorted(
            (f for f in videos_dir.iterdir() if f.is_file() and f.suffix.lower() in _VIDEO_EXTS),
            key=lambda f: f.name,
        )
        subs = sorted(
            (f for f in subs_dir.iterdir() if f.is_file() and f.suffix.lower() in SUBTITLE_EXTS),
            key=lambda f: f.name,
        )
        return {**pair_by_stem(videos, subs).to_dict(), "error": None}

    def pair_embed_subtitles(self, video_paths: list[str], subtitle_paths: list[str]) -> dict:
        """Empareja por nombre videos y subtítulos elegidos a mano (ver scan_embed_subtitles)."""
        return pair_by_stem(_paths(video_paths), _paths(subtitle_paths)).to_dict()

    def plan_embed_subtitles(self, options: dict) -> dict:
        """
        Qué va a hacer Incrustar subtítulos, sin ejecutarlo: por cada video, su subtítulo y su
        duración. La salida es el propio video (se modifica en su sitio).

        Opciones (claves snake_case; ver core/models.py::EmbedSubtitlesOptions): las mismas que
        run_embed_subtitles, sin job_id. Conviene enviar `durations` para no lanzar ffprobe.

        Nunca lanza: devuelve {"error": "mensaje"} si algo falla; si todo va bien,
            {"output_dir" (carpeta del primer video), "language", "total_duration",
             "files": [{index, name, path, subtitle, subtitle_name, duration, output, output_name}]}
        No crea carpetas ni escribe nada.
        """
        try:
            opts = EmbedSubtitlesOptions.from_dict(options)
            return resolve_embed_subtitles(
                opts, lambda path: get_duration(config.FFPROBE_BIN, path)
            ).to_dict()
        except Exception as exc:  # noqa: BLE001 - el frontend solo necesita el mensaje
            return {"error": describe_error(exc)}

    def run_embed_subtitles(self, options: dict) -> None:
        """
        Agrega a cada video su subtítulo como pista soft (sin recodificar), en el propio video
        (reemplaza las pistas de subtítulos que tuviera). Retorna de inmediato: el avance llega
        por los eventos audiotools:start/log/progress/done (todos con job_id). Cualquier error llega
        como audiotools:done con success=false y error, nunca como excepción.

        Opciones: ver plan_embed_subtitles, más job_id (generado por el frontend).
        """
        events = JobEvents(
            lambda event, detail: self._dispatch(event, detail),
            tool="embed_subtitles",
            job_id=job_id_from(options),
        )
        with job_errors(events):
            opts = EmbedSubtitlesOptions.from_dict(options)
            plan = resolve_embed_subtitles(opts, lambda path: get_duration(config.FFPROBE_BIN, path))
            commands = EmbedSubtitlesAction().build_commands(plan)
            run_ffmpeg_commands(self._ffmpeg, commands, events, cleanup=lambda: remove_temps(plan))

    # — Pipeline ————————————————————————————————————————————————————————————

    def get_pipeline_catalog(self) -> dict:
        """Lo que el editor necesita: las tools con sus puertos, la versión y la plantilla de referencia."""
        return {
            "schema_version": PIPELINE_SCHEMA_VERSION,
            "tools": [t.to_dict() for t in PIPELINE_TOOLS.values()],
            "default_template": asmr_template(),
        }

    def list_pipeline_templates(self) -> list[dict]:
        return self._pipeline_store.list_templates()

    def get_pipeline_template(self, template_id: str) -> dict | None:
        try:
            return self._pipeline_store.get_template(template_id)
        except ValueError:
            return None

    def save_pipeline_template(self, template: dict) -> dict:
        """
        Guarda una plantilla si su FORMA es válida, aunque tenga problemas de contenido (se pueden
        guardar a medias). Nunca lanza: {"ok": True, "issues": [...]} o {"error": "mensaje"}.
        """
        try:
            parsed = _parse_pipeline(template)
            self._pipeline_store.save_template(parsed.to_dict())
            return {"ok": True, "issues": static_issues(parsed)}
        except Exception as exc:  # noqa: BLE001
            return {"error": describe_error(exc)}

    def delete_pipeline_template(self, template_id: str) -> bool:
        try:
            return self._pipeline_store.delete_template(template_id)
        except ValueError:
            return False

    def validate_pipeline(self, template: dict) -> dict:
        """Validación sin disco. Nunca lanza: {"issues": [...]} o {"error": "mensaje"} (forma inválida)."""
        try:
            return {"issues": static_issues(_parse_pipeline(template))}
        except Exception as exc:  # noqa: BLE001
            return {"error": describe_error(exc)}

    def preview_pipeline(self, template: dict, base_folder: str, overrides: dict | None = None,
                         folders: dict | None = None) -> dict:
        """
        Vista previa con los archivos de la carpeta base: {"sources", "steps", "issues"} (ver
        core/pipeline/validate.py::preview). `folders` (opcional): {source_id: carpeta relativa}
        elegida a mano en lugar de la de la regla. Nunca lanza: {"error": "mensaje"} si la forma no
        vale. No escribe nada.
        """
        try:
            return pipeline_preview(_parse_pipeline(template), base_folder, overrides, host=_PipelineHost(self),
                                    folders=folders)
        except Exception as exc:  # noqa: BLE001
            return {"error": describe_error(exc)}

    def run_pipeline(self, options: dict) -> dict:
        """
        Arranca un pipeline. options: {template, base_folder, run_params?, overrides?, folders?, run_id?}.
        Retorna de inmediato {"run_id"} y el avance llega por audiotools:pipeline:run (el estado
        completo, en cada cambio) y audiotools:pipeline:alert (cuando un paso falla); los pasos emiten
        además sus propios audiotools:* con su job_id. Si la vista previa tiene errores no arranca.
        Nunca lanza: {"error": "mensaje"}.
        """
        try:
            if not isinstance(options, dict):
                raise ValueError("Las opciones deben ser un objeto.")
            template = _parse_pipeline(options.get("template"))
            base_folder = options.get("base_folder") or ""
            overrides = options.get("overrides") or {}
            run_params = options.get("run_params") or {}
            if not isinstance(run_params, dict) or not all(isinstance(v, str) for v in run_params.values()):
                raise ValueError("Los parámetros de la ejecución deben ser textos.")
            folders = options.get("folders") or {}
            check = pipeline_preview(template, base_folder, overrides, host=_PipelineHost(self), folders=folders)
            if has_errors(check["issues"]):
                first = next(i for i in check["issues"] if i["level"] == "error")
                raise ValueError("El pipeline tiene errores: " + first["message"])
            run_id = options.get("run_id") or new_run_id()
            self._pipeline.start(template, base_folder, run_params, overrides, run_id, folders)
            return {"run_id": run_id}
        except Exception as exc:  # noqa: BLE001
            return {"error": describe_error(exc)}

    def cancel_pipeline(self) -> None:
        self._pipeline.cancel()

    def approve_pipeline_renames(self, run_id: str, decisions: list) -> dict:
        """
        La confirmación del paso «Traducir nombres» (con «pedir confirmación»): decisions =
        [{"key", "new", "apply"}], una por fila de la propuesta (`approval` del paso). Las que no
        vienen o van con apply=False conservan su nombre. Nunca lanza: {"ok": True} o {"error"}.
        """
        try:
            self._pipeline.approve(run_id, decisions)
            return {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return {"error": describe_error(exc)}

    def resume_pipeline(self, run_id: str) -> dict:
        """Retoma una ejecución guardada desde su primer paso no terminado. Nunca lanza."""
        try:
            run = self._pipeline_store.get_run(run_id)
            if run is None:
                raise ValueError("No se encontró esa ejecución.")
            _parse_pipeline(run.get("template"))  # una plantilla de otra versión no se retoma
            self._pipeline.resume(run)
            return {"run_id": run_id}
        except Exception as exc:  # noqa: BLE001
            return {"error": describe_error(exc)}

    def get_pipeline_run(self, run_id: str) -> dict | None:
        active = self._pipeline.snapshot()
        if active and active.get("run_id") == run_id:
            return active
        try:
            return self._pipeline_store.get_run(run_id)
        except ValueError:
            return None

    def list_pipeline_runs(self) -> list[dict]:
        return self._pipeline_store.list_runs()

    def get_active_pipeline_run(self) -> dict | None:
        """La ejecución en curso (para reconectarse si la UI se recargó), o None."""
        return self._pipeline.snapshot() if self._pipeline.running else None

    # — Transcribe ——————————————————————————————————————————————————————————

    def check_remote_server(self) -> dict:
        """
        Busca el mediador en la red (discovery UDP) y, si lo encuentra,
        pregunta su estado y qué modelos de WHISPER tiene disponibles —
        todo en un solo llamado para que la card remota del frontend no
        necesite tres viajes separados. Nunca lanza excepción: cualquier
        problema de red se traduce en {"found": False}.
        """
        return _check_mediator(lambda client: client.get_available_models())

    def check_remote_translation_server(self) -> dict:
        """
        Igual que check_remote_server(), pero para traducción: mismo
        descubrimiento y mismo /status (el mediador solo soporta un job
        a la vez sea cual sea el tipo, así que "ocupado" significa lo
        mismo para las dos), pero devuelve los modelos .gguf disponibles
        en vez de los de whisper. Nunca lanza excepción.
        """
        return _check_mediator(lambda client: client.get_translation_models())

    def plan_transcribe(self, options: dict) -> dict:
        """
        Qué va a producir Transcribe, sin ejecutarlo: carpeta de salida y, por cada audio, su
        duración y la transcripción que se escribirá (y si ya existe y se sobrescribirá).
        Es la misma planificación que usa run_transcribe.

        Opciones (claves snake_case; ver core/models.py::TranscribeOptions): las mismas que
        run_transcribe, sin job_id. Conviene enviar `durations` (ya conocidas por el frontend)
        para no lanzar ffprobe en cada consulta.

        Nunca lanza: devuelve {"error": "mensaje"} si algo falla (opciones inválidas, carpeta
        base inexistente, subcarpeta con ruta, dos audios con el mismo nombre...); si todo va bien,
            {
              "output_dir": str,
              "files": [{index, name, path, duration, output, output_name, exists}, ...],
              "total_duration": float
            }
        No crea carpetas ni escribe nada.
        """
        try:
            opts = TranscribeOptions.from_dict(options)
            configs = resolve_transcribe(opts, lambda path: get_duration(config.FFPROBE_BIN, path))
            return TranscribeAction().plan(configs).to_dict()
        except Exception as exc:  # noqa: BLE001 - el frontend solo necesita el mensaje
            return {"error": describe_error(exc)}

    def run_transcribe(self, options: dict) -> None:
        """
        Transcribe cada audio y escribe <base_folder>/transcriptions/<subcarpeta>/<nombre>.<formato>.
        Retorna de inmediato: el avance llega por los eventos audiotools:start/log/progress/done
        (todos con job_id) y, además, audiotools:transcribe:file_log (los mensajes de cada archivo).
        Cualquier error llega como audiotools:done con success=false y error, nunca como excepción.

        Opciones (claves snake_case): las mismas que plan_transcribe, más job_id (generado por el
        frontend). `target` decide dónde se ejecuta: {"mode": "local"} (faster-whisper en esta PC)
        o {"mode": "remote", "host", "port"} (el mediador de la red); todo lo demás es idéntico.
        Ver core/models.py::TranscribeOptions.
        """
        events = JobEvents(
            lambda event, detail: self._dispatch(event, detail),
            tool="transcribe",
            job_id=job_id_from(options),
        )
        with job_errors(events):
            opts = TranscribeOptions.from_dict(options)
            configs = resolve_transcribe(opts, lambda path: get_duration(config.FFPROBE_BIN, path))
            plan = TranscribeAction().plan(configs)

            if opts.target is not None:
                from core.transcription.remote_whisper_runner import RemoteWhisperRunner

                runner = RemoteWhisperRunner(opts.target.host, opts.target.port)
                self._active_remote_runner = runner
            else:
                # Solo tiene sentido liberar VRAM local de traducción cuando el modelo de whisper
                # también va a cargarse en esta misma máquina: un mediador remoto no compite por ella.
                self._unload_all_translation_models()
                runner = self._whisper

            def release_remote() -> None:
                if opts.target is not None:
                    self._active_remote_runner = None

            def emit_file_log(file_index: int, message: str) -> None:
                self._dispatch("audiotools:transcribe:file_log", {
                    "job_id": events.job_id,
                    "file_index": file_index,
                    "message": message,
                })

            try:
                run_transcription(runner, configs, plan, events, emit_file_log, on_finished=release_remote)
            except BaseException:
                release_remote()  # el runner no llegó a arrancar: no queda nada que cancelar
                raise

    # — Diálogos nativos ———————————————————————————————————————————————————

    def pick_files(self, file_types: list[str] | None = None, base_folder: str | None = None, media_type: str = 'audio') -> list[str]:
        if file_types:
            exts = ";".join(file_types)
            label = {"audio": "Audio files", "image": "Image files"}.get(media_type, "Video files")
            types = (f"{label} ({exts})", "All files (*.*)")
        else:
            types = ("All files (*.*)",)

        directory = str(config.DEFAULT_BASE_FOLDER)
        if base_folder:
            subfolder = {"audio": "audios", "image": "images"}.get(media_type, "videos")
            sub_dir = Path(base_folder) / subfolder
            directory = str(sub_dir) if sub_dir.is_dir() else base_folder

        result = self._window.create_file_dialog(
            webview.OPEN_DIALOG,
            allow_multiple=True,
            file_types=types,
            directory=directory,
        )
        return list(result) if result else []

    def pick_image(self, base_folder: str | None = None) -> str | None:
        directory = str(config.DEFAULT_BASE_FOLDER)
        if base_folder:
            images_dir = Path(base_folder) / 'images'
            directory = str(images_dir) if images_dir.is_dir() else base_folder

        result = self._window.create_file_dialog(
            webview.OPEN_DIALOG,
            file_types=("Image files (*.png;*.jpg;*.jpeg;*.webp)",
                        "All files (*.*)"),
            directory=directory,
        )
        return result[0] if result else None

    def pick_folder(self, initial_dir: str | None = None) -> str | None:
        """Elegir una carpeta. `initial_dir` (opcional): dónde abre el diálogo si existe."""
        start = initial_dir if initial_dir and Path(initial_dir).is_dir() else config.DEFAULT_BASE_FOLDER
        result = self._window.create_file_dialog(
            webview.FOLDER_DIALOG,
            directory=str(start),
        )
        return result[0] if result else None

    def scan_media_folder(self, folder_path: str, media_type: str) -> dict:
        """
        Escanea ./audios o ./videos según media_type ('audio' | 'video').
        Retorna { files: [...], error: str | None }
        """

        exts = _AUDIO_EXTS if media_type == 'audio' else _VIDEO_EXTS
        subfolder = 'audios' if media_type == 'audio' else 'videos'
        target = Path(folder_path) / subfolder

        if not target.is_dir():
            return {'files': [], 'error': f'No existe la carpeta ./{subfolder}'}

        files = sorted(
            [f for f in target.iterdir() if f.is_file() and f.suffix.lower() in exts],
            key=lambda f: f.name,
        )
        return {'files': [str(f) for f in files], 'error': None}

    def get_file_info(self, file_path: str) -> dict:
        p = Path(file_path)
        size_mb = round(p.stat().st_size / (1024 * 1024), 2)
        try:
            duration = get_duration(config.FFPROBE_BIN, p)
        except (ValueError, Exception):
            duration = 0.0
        return {
            "name": p.name,
            "size_mb": size_mb,
            "duration_seconds": duration,
            "path": str(p),
        }

    def open_file(self, file_path: str) -> None:
        """Abre el archivo (o la carpeta) con la aplicación predeterminada del sistema."""
        import os
        os.startfile(os.path.normpath(file_path))

    def open_folder(self, file_path: str) -> None:
        """
        Abre la carpeta que contiene el archivo y lo selecciona. La ruta se normaliza: el Explorador
        no entiende "C:/a/b" (con barras normales abre otra carpeta).
        """
        import os
        import subprocess
        subprocess.Popen(['explorer', '/select,', os.path.normpath(file_path)])

    def get_chapters_for_file(self, file_path: str) -> list[dict]:
        """
        Retorna los chapters de un archivo.
        Lista vacía si no tiene chapters.
        """
        return get_chapters(config.FFPROBE_BIN, Path(file_path))

    def get_file_for_diverge(self, base_folder: str) -> dict | None:
        """
        Auto-detecta el archivo a diverger en base_folder/audios/:
          1. Busca el archivo cuyo stem coincide con el nombre de la carpeta base
          2. Si no, retorna el de mayor duración
          3. Si no hay archivos, retorna None

        Retorna { name, size_mb, duration_seconds, path } o None. La elección vive en
        core.actions.diverge_audio.find_diverge_source (probada sin ffprobe).
        """
        target = find_diverge_source(
            Path(base_folder), _AUDIO_EXTS, lambda f: get_duration(config.FFPROBE_BIN, f),
        )
        if target is None:
            return None

        return self.get_file_info(str(target))

    def detect_encoders(self) -> dict:
        """
        Qué encoders de video hay disponibles: {"cpu": True, "nvidia": bool, ...}.
        Se averigua una sola vez por sesión (lanza ffmpeg varias veces) y se recuerda.
        """
        return self._encoder_probe.available()

    def scan_images_folder(self, base_folder: str) -> dict | None:
        """
        Busca la imagen más pequeña en base_folder/images/.
        Si supera 200kb, la optimiza con image_optimizer.
        Retorna { path, name, optimized } o None si no hay imágenes.
        """
        from util.image_optimizer import optimize_image, SUPPORTED_EXTS

        images_dir = Path(base_folder) / "images"
        if not images_dir.is_dir():
            return None

        images = [
            f for f in images_dir.iterdir()
            if f.is_file() and f.suffix.lower() in SUPPORTED_EXTS
            and "_opt" not in f.stem  # excluir las ya optimizadas
        ]
        if not images:
            return None

        smallest = min(images, key=lambda f: f.stat().st_size)
        optimized_path = optimize_image(smallest)
        optimized = optimized_path != smallest

        return {
            "path":      str(optimized_path),
            "name":      optimized_path.name,
            "optimized": optimized,
        }

    def scan_images(self, base_folder: str) -> dict:
        """
        Lista las imágenes de base_folder/images (sin las ya optimizadas, '_opt'), sin tocarlas
        (a diferencia de scan_images_folder, que optimiza la que elige).
        Retorna { files: [...], error: str | None }
        """
        from util.image_optimizer import OPT_SUFFIX

        images_dir = Path(base_folder) / "images"
        if not images_dir.is_dir():
            return {"files": [], "error": "No existe la carpeta ./images"}

        files = sorted(
            [f for f in images_dir.iterdir()
             if f.is_file() and f.suffix.lower() in SUPPORTED_EXTS
             and not f.stem.endswith(OPT_SUFFIX)],
            key=lambda f: f.name,
        )
        return {"files": [str(f) for f in files], "error": None}

    def scan_audio_parts_or_audios(self, base_folder: str) -> dict:
        """
        Busca audios en ./audios/parts primero.
        Si no existe o está vacía, busca en ./audios.
        Retorna { files: [...], source: str, error: str | None }
        """
        base = Path(base_folder)

        for subfolder in ['audios/parts', 'audios']:
            target = base / subfolder
            if not target.is_dir():
                continue
            files = sorted(
                [f for f in target.iterdir()
                 if f.is_file() and f.suffix.lower() in _AUDIO_EXTS],
                key=lambda f: f.name,
            )
            if files:
                return {
                    'files':  [str(f) for f in files],
                    'source': f'./{subfolder}',
                    'error':  None,
                }

        return {
            'files':  [],
            'source': '',
            'error':  'No se encontraron audios en ./audios/parts ni ./audios',
        }

    def scan_translate_input(self, base_folder: str) -> dict:
        """
        Busca .srt en ./transcriptions/japanese primero, luego ./transcriptions/chinese.
        Retorna { files: [...], source: str, error: str | None }
        """
        base = Path(base_folder)
        for lang in ('japanese', 'chinese'):
            target = base / 'transcriptions' / lang
            if not target.is_dir():
                continue
            files = sorted(
                [f for f in target.iterdir() if f.is_file()
                 and f.suffix.lower() == '.srt'],
                key=lambda f: f.name,
            )
            if files:
                return {'files': [str(f) for f in files], 'source': lang, 'error': None}

        return {
            'files': [],
            'source': '',
            'error': 'No se encontraron .srt en ./transcriptions/japanese ni ./transcriptions/chinese',
        }

    # — Translate: .srt —————————————————————————————————————————————————

    def plan_translate(self, options: dict) -> dict:
        """
        Qué va a producir Translate (SRT), sin ejecutarlo: carpeta de salida y, por cada .srt,
        dónde quedará su traducción (y si ya existe y se sobrescribirá). Es la misma
        planificación que usa run_translate.

        Opciones (claves snake_case; ver core/models.py::TranslateOptions): las mismas que
        run_translate, sin job_id.

        Nunca lanza: devuelve {"error": "mensaje"} si algo falla (opciones inválidas, carpeta
        base o algún .srt inexistente, subcarpeta con ruta, dos .srt que darían la misma
        salida...); si todo va bien, {"output_dir": str, "files": [...]}. No crea carpetas ni
        escribe nada.
        """
        try:
            opts = TranslateOptions.from_dict(options)
            return resolve_translate(opts).to_dict()
        except Exception as exc:  # noqa: BLE001 - el frontend solo necesita el mensaje
            return {"error": describe_error(exc)}

    def run_translate(self, options: dict) -> None:
        """
        Traduce una cola de .srt (todos deben pertenecer a la misma obra, ya que título/work_info
        se generan una sola vez para toda la corrida). Salida en
        {base_folder}/transcriptions/{output_subfolder}. Retorna de inmediato: el avance llega
        por los eventos audiotools:start/log/progress/done (todos con job_id) y, además, los
        audiotools:translation:* propios (ver core/translation/job.py). Cualquier error antes de
        arrancar el hilo llega como audiotools:done con success=false y error, nunca como
        excepción.

        Opciones (claves snake_case): las mismas que plan_translate, más job_id (generado por el
        frontend). `target` decide dónde se ejecuta: {"mode": "local"} (el modelo se carga en
        esta PC) o {"mode": "remote", "host", "port"} (el mediador de la red); todo lo demás es
        idéntico. Ver core/models.py::TranslateOptions.
        """
        events = JobEvents(
            lambda event, detail: self._dispatch(event, detail),
            tool="translate",
            job_id=job_id_from(options),
        )
        with job_errors(events):
            opts = TranslateOptions.from_dict(options)
            plan = resolve_translate(opts)

            if opts.target is not None:
                from core.translation.remote_backend import RemoteLlamaBackend
                runner = TranslateRunner(
                    backend=RemoteLlamaBackend(opts.target.host, opts.target.port, on_log=events.log),
                )
                self._active_remote_runner = runner
            else:
                # Mismo orden que antes del contrato: primero whisper (otro proceso que compite
                # por la misma VRAM), después los otros dos traductores LLM.
                self._whisper.unload()
                self._unload_all_translation_models(except_="srt")
                runner = self._translate_runner

            def release_remote() -> None:
                if opts.target is not None:
                    self._active_remote_runner = None

            # Remoto: la sesión con el mediador se cierra ANTES del `done`, para que quien lo espera
            # (el pipeline, otra tool) ya encuentre el mediador libre. Local: el modelo queda
            # cargado para la próxima corrida, como siempre.
            close_remote = runner.unload if opts.target is not None else None

            def emit(event: str, detail: dict) -> None:
                self._dispatch(event, detail)

            try:
                run_translate_job(
                    runner, plan, opts, events, emit, on_finished=release_remote, before_done=close_remote,
                )
            except BaseException:
                release_remote()  # el runner no llegó a arrancar: no queda nada que cancelar
                raise

    def list_translation_models(self) -> list[str]:
        return self._translate_runner.list_models()

    # — Translate: chapters ——————————————————————————————————————

    def plan_translate_chapters(self, options: dict) -> dict:
        """
        Qué va a traducir Chapters: los capítulos ya existentes de cada archivo (ffprobe, de
        solo lectura). Nunca lanza: {"error": "mensaje"} si algo falla (archivo inexistente,
        algún archivo sin capítulos...); si todo va bien, {"files": [...]}. No escribe nada.
        """
        try:
            opts = ChaptersOptions.from_dict(options)
            get_chapters_bound = lambda p: get_chapters(config.FFPROBE_BIN, p)
            return resolve_translate_chapters(opts, get_chapters_bound).to_dict()
        except Exception as exc:  # noqa: BLE001
            return {"error": describe_error(exc)}

    def run_translate_chapters(self, options: dict) -> None:
        """
        Traduce los títulos de los capítulos de una cola de archivos — NO escribe nada en disco
        (ver el docstring de core.models.ChaptersOptions): termina en
        audiotools:translation:preview_ready con los títulos traducidos de toda la cola, para que
        el usuario confirme o edite antes de llamar a apply_translated_chapters.

        Opciones: ver plan_translate_chapters, más job_id y target (igual que run_translate).
        """
        events = JobEvents(
            lambda event, detail: self._dispatch(event, detail),
            tool="translate_chapters",
            job_id=job_id_from(options),
        )
        with job_errors(events):
            opts = ChaptersOptions.from_dict(options)
            get_chapters_bound = lambda p: get_chapters(config.FFPROBE_BIN, p)
            plan = resolve_translate_chapters(opts, get_chapters_bound)

            if opts.target is not None:
                from core.translation.remote_backend import RemoteLlamaBackend
                runner = ChaptersTranslateRunner(
                    backend=RemoteLlamaBackend(opts.target.host, opts.target.port, on_log=events.log),
                )
                self._active_remote_runner = runner
            else:
                self._whisper.unload()
                self._unload_all_translation_models(except_="chapters")
                runner = self._chapters_runner

            def release_remote() -> None:
                if opts.target is not None:
                    self._active_remote_runner = None

            # Remoto: la sesión con el mediador se cierra ANTES del `done`, para que quien lo espera
            # (el pipeline, otra tool) ya encuentre el mediador libre. Local: el modelo queda
            # cargado para la próxima corrida, como siempre.
            close_remote = runner.unload if opts.target is not None else None

            def emit(event: str, detail: dict) -> None:
                self._dispatch(event, detail)

            try:
                run_translate_chapters_job(
                    runner, plan, opts, events, emit, on_finished=release_remote, before_done=close_remote,
                )
            except BaseException:
                release_remote()
                raise

    def apply_translated_chapters(self, items: list[dict]) -> dict:
        """
        Escribe los capítulos confirmados (y editados, si corresponde) de la vista previa — ver
        audiotools:translation:preview_ready. items: [{"path", "chapters": [{"start","end","title"}
        ...]}], ya filtrados del lado del frontend a solo los capítulos marcados.

        Cada archivo se escribe IN-PLACE (mismo path de siempre, sin copia ni carpeta nueva).
        Nunca lanza: un archivo que falla se reporta en "errors" y se sigue con el resto.
        Devuelve {"applied": [...], "errors": [...]}.
        """
        # get_chapters: los capítulos desmarcados no llegan en items; apply los relee del
        # archivo para no borrarlos al reescribirlo.
        return ChaptersAction().apply(
            config.FFMPEG_BIN, items, get_chapters=lambda p: get_chapters(config.FFPROBE_BIN, p),
        )

    # — Translate: nombres de archivo ——————————————————————————

    def scan_filenames_folder(self, folder: str) -> list[dict]:
        """
        Escanea `folder` recursivamente y detecta el idioma de cada nombre
        de archivo (sin IA). Ver FilenameTranslateRunner.scan().
        """
        return self._filenames_runner.scan(Path(folder))

    def run_translate_filenames_preview(self, options: dict) -> None:
        """
        Traduce los nombres marcados como needs_translation en options["files"] (resultado de
        scan_filenames_folder). NO renombra nada todavía: termina en
        audiotools:translation:preview_ready con el resultado (editable del lado del frontend),
        para que el usuario confirme antes de que apply_filename_renames toque el disco.

        Opciones: ver core.models.FilenamesOptions — files, raw_publisher_info, base_prompt,
        glossary, model, n_gpu_layers, n_ctx, temperature, target, job_id. target decide dónde
        corre el modelo; scan_filenames_folder/apply_filename_renames (que tocan el disco del
        cliente) siguen siendo siempre locales sea cual sea el modo.
        """
        events = JobEvents(
            lambda event, detail: self._dispatch(event, detail),
            tool="translate_filenames",
            job_id=job_id_from(options),
        )
        with job_errors(events):
            opts = FilenamesOptions.from_dict(options)

            if opts.target is not None:
                from core.translation.remote_backend import RemoteLlamaBackend
                runner = FilenameTranslateRunner(
                    backend=RemoteLlamaBackend(opts.target.host, opts.target.port, on_log=events.log),
                )
                self._active_remote_runner = runner
            else:
                self._whisper.unload()
                self._unload_all_translation_models(except_="filenames")
                runner = self._filenames_runner

            def release_remote() -> None:
                if opts.target is not None:
                    self._active_remote_runner = None

            # Remoto: la sesión con el mediador se cierra ANTES del `done`, para que quien lo espera
            # (el pipeline, otra tool) ya encuentre el mediador libre. Local: el modelo queda
            # cargado para la próxima corrida, como siempre.
            close_remote = runner.unload if opts.target is not None else None

            def emit(event: str, detail: dict) -> None:
                self._dispatch(event, detail)

            try:
                run_translate_filenames_job(
                    runner, opts, events, emit, on_finished=release_remote, before_done=close_remote,
                )
            except BaseException:
                release_remote()
                raise

    def apply_filename_renames(self, renames: list[list[str]]) -> dict:
        """
        renames: [[old_path, new_name], ...] — solo los que el usuario dejo
        confirmados en la vista previa. Devuelve
        { renamed: [{old, new}], errors: [{path, error}] }.
        """
        pairs = [(r[0], r[1]) for r in renames]
        return self._filenames_runner.apply_renames(pairs)

    # — Translate: prompts por idioma ———————————————————————

    def list_prompt_languages(self) -> list[str]:
        return translation_prompts.list_languages()

    def get_translation_prompt(self, language: str, kind: str) -> str:
        return translation_prompts.get_translation_prompt(language, kind)

    def save_translation_prompt(self, language: str, kind: str, content: str) -> None:
        translation_prompts.save_translation_prompt(language, kind, content)

    def get_glossary(self, language: str) -> str:
        return translation_prompts.get_glossary(language)

    def save_glossary(self, language: str, content: str) -> None:
        translation_prompts.save_glossary(language, content)

    # NUEVOS — prompt compartido (work_info_extraction / title_translation).
    # A diferencia de los prompts por idioma, estos son únicos para todo el
    # proyecto y los usan las tres tools de traducción.
    def get_shared_prompt(self, name: str) -> str:
        return translation_prompts.get_shared_prompt(name)

    def save_shared_prompt(self, name: str, content: str) -> None:
        translation_prompts.save_shared_prompt(name, content)

    def open_directory(self, path: str) -> None:
        """Abre la carpeta con el explorador de archivos del sistema."""

        if sys.platform == "win32":
            os.startfile(path)
        else:
            subprocess.Popen(["xdg-open", path])
