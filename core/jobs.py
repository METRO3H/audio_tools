"""
core/jobs.py
------------
Contrato común de ejecución de jobs: tools que corren en un hilo de fondo y
reportan su avance al frontend mediante eventos.

Piezas:
    FfmpegCommand         un comando de ffmpeg + lo que el progreso necesita saber
    JobEvents             emisor de los eventos de UN job (start/log/progress/done)
    job_id_from           lee el job_id de unas opciones sin validarlas
    job_errors            convierte cualquier excepción en done{success:false, error}
    job_cancelled         ¿terminó el job porque el usuario lo canceló?
    run_ffmpeg_commands   ejecuta una lista de comandos (uno por elemento) en un FFmpegRunner
    run_ffmpeg_single     ejecuta UN comando que procesa varios elementos (p. ej. Merge)
    locate_progress       qué elemento va procesando un comando único, según el avance global

Este módulo no conoce a pywebview: `emit` es cualquier callable
(evento, detalle) -> None. api.py lo conecta con window.evaluate_js y los
tests con una lista.

Eventos (los nombres `audiotools:*` no cambian; se añaden `start` y `job_id`):
    audiotools:start     { job_id, tool, total, prepare? }
    audiotools:log       { job_id, message }
    audiotools:progress  { job_id, value, file_index, file_progress, completed, total, prepare_progress? }
    audiotools:done      { job_id, tool, success, cancelled, error?, warning?, elapsed? }

Cancelar NO es un error: llega como done{success:false, cancelled:true} y sin
`error`. `cancelled` solo puede ser true si success es false.

`warning` acompaña a un job que terminó bien pero con algo que el usuario debe
saber (p. ej. el audio se unió pero no se pudieron incrustar los capítulos).

`prepare` / `prepare_progress` (opcionales, ver run_ffmpeg_prepared): un paso previo que comparten
todos los elementos (p. ej. el clip del slideshow). `prepare` es su nombre para mostrar y llega en
`start`; `prepare_progress` (0..1) acompaña a cada `progress` mientras ese paso corre. Un `progress`
sin `prepare_progress` en un job que tiene `prepare` significa que el paso previo ya terminó.

`elapsed` es opcional: el tiempo total medido por el propio backend (más preciso
que aproximarlo del lado del frontend con Date.now()). Sin él, el frontend cae
a su propio cálculo.

`job_id` lo genera el frontend y viaja en las opciones; así el frontend puede
descartar eventos rezagados de una ejecución anterior (p. ej. el `done` de un
job cancelado) sin carrera con la respuesta de la llamada.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

Emit = Callable[[str, dict], None]

_MAX_JOB_ID_LEN = 64


@dataclass(frozen=True)
class FfmpegCommand:
    """
    Un comando de ffmpeg listo para ejecutar.

    args      argumentos para ffmpeg (sin el binario)
    duration  duración esperada de la SALIDA en segundos; el runner la usa para
              convertir `time=` de ffmpeg en progreso. None/0 = sin progreso fino
    output    archivo que produce (informativo)
    label     nombre corto para mostrar/loguear
    finalize  se llama (en el hilo del runner) solo si el comando terminó bien, p. ej. para
              reemplazar el original por el temporal que escribió ffmpeg. Si lanza, ese archivo
              cuenta como fallido y el job termina con error (los demás comandos siguen)
    """

    args: list[str]
    duration: Optional[float] = None
    output: Optional[Path] = None
    label: str = ""
    finalize: Optional[Callable[[], None]] = None


class JobEvents:
    """Emisor de eventos de un único job. Todos los eventos llevan su job_id."""

    def __init__(self, emit: Emit, tool: str, job_id: Optional[str] = None):
        self._emit = emit
        self.tool = tool
        self.job_id = job_id

    def start(self, total: int, prepare: Optional[str] = None) -> None:
        detail: dict[str, Any] = {"job_id": self.job_id, "tool": self.tool, "total": total}
        if prepare is not None:
            detail["prepare"] = prepare
        self._emit("audiotools:start", detail)

    def log(self, message: str) -> None:
        self._emit("audiotools:log", {"job_id": self.job_id, "message": message})

    def progress(
        self,
        value: float,
        file_index: int,
        file_progress: float,
        completed: int,
        total: int,
        prepare_progress: Optional[float] = None,
    ) -> None:
        detail: dict[str, Any] = {
            "job_id": self.job_id,
            "value": value,
            "file_index": file_index,
            "file_progress": file_progress,
            "completed": completed,
            "total": total,
        }
        if prepare_progress is not None:
            detail["prepare_progress"] = prepare_progress
        self._emit("audiotools:progress", detail)

    def done(
        self,
        success: bool,
        error: Optional[str] = None,
        cancelled: bool = False,
        warning: Optional[str] = None,
        elapsed: Optional[float] = None,
    ) -> None:
        detail: dict[str, Any] = {
            "job_id": self.job_id,
            "tool": self.tool,
            "success": success,
            "cancelled": cancelled and not success,
        }
        if error is not None:
            detail["error"] = error
        if warning is not None:
            detail["warning"] = warning
        if elapsed is not None:
            detail["elapsed"] = elapsed
        self._emit("audiotools:done", detail)


def job_id_from(options: Any) -> Optional[str]:
    """
    Extrae el job_id de unas opciones SIN validarlas, para poder reportar
    errores de validación con el job_id correcto. Devuelve None si no hay uno
    utilizable.
    """
    if not isinstance(options, dict):
        return None
    job_id = options.get("job_id")
    if isinstance(job_id, str) and 0 < len(job_id) <= _MAX_JOB_ID_LEN:
        return job_id
    return None


def job_cancelled(runner: Any, success: bool) -> bool:
    """
    ¿El job terminó porque el usuario lo canceló? Solo si NO tuvo éxito: si se
    pidió cancelar justo cuando el job ya había terminado bien, cuenta como éxito.
    Los runners sin `was_cancelled` se consideran no cancelados.
    """
    return (not success) and bool(getattr(runner, "was_cancelled", False))


def describe_error(exc: BaseException) -> str:
    """Mensaje legible para el usuario. ValueError = error esperado y ya redactado."""
    if isinstance(exc, ValueError):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


@contextmanager
def job_errors(events: JobEvents) -> Iterator[None]:
    """
    Cualquier excepción dentro del bloque se reporta como
    `log` + `done{success:false, error}` y NO se propaga.

    Sin esto, un fallo anterior al arranque del hilo (opciones inválidas,
    ffprobe que no puede leer el archivo...) llega al frontend como un rechazo
    sin capturar y la pantalla se queda en "Procesando...".
    """
    try:
        yield
    except Exception as exc:  # noqa: BLE001 - es justo la red de seguridad
        message = describe_error(exc)
        events.log(f"[error] {message}")
        events.done(False, message)


def _sequential_callbacks(events: JobEvents, total: int):
    """
    Callbacks estándar para FFmpegRunner.run_sequential.

    Mantiene exactamente la semántica de progreso que tenía la antigua
    api._make_sequential_callbacks (retirada: ya no tenía usos, las tools
    que la usaban están todas migradas a este contrato): `value` es el
    avance global; `file_progress`, el del archivo en curso.
    """
    state = {"current": 0}

    def on_log(message: str) -> None:
        events.log(message)

    def on_progress(value: float) -> None:
        current = state["current"]
        events.progress((current + value) / total, current, value, current, total)

    def on_file_start(index: int) -> None:
        state["current"] = index
        events.progress(index / total, index, 0, index, total)

    def on_file_done(index: int) -> None:
        events.progress((index + 1) / total, index, 1, index + 1, total)

    return on_log, on_progress, on_file_start, on_file_done


def run_ffmpeg_commands(
    runner, commands: list[FfmpegCommand], events: JobEvents, cleanup=None
) -> None:
    """
    Emite `start` y arranca los comandos, en orden, en el hilo del runner.
    Retorna de inmediato; `log`/`progress`/`done` llegan después por `events`.

    Tras cada comando que termina bien se llama a su `finalize` (si tiene). Si un `finalize`
    lanza, se loguea, se sigue con el resto y el job termina con done{success:false, error}.
    `cleanup()` se llama siempre antes del `done` (p. ej. borrar temporales); si falla, el job
    termina igual.

    Lanza ValueError si no hay comandos (dentro de `job_errors` se convierte en
    un error visible).
    """
    if not commands:
        raise ValueError("No hay nada que procesar.")

    total = len(commands)
    on_log, on_progress, on_file_start, on_file_done = _sequential_callbacks(events, total)
    failures: list[str] = []

    def file_done(index: int) -> None:
        finalize = commands[index].finalize
        if finalize is not None:
            try:
                finalize()
            except Exception as exc:  # noqa: BLE001 - se reporta en el done
                message = describe_error(exc)
                failures.append(message)
                events.log(f"[error] {message}")
        on_file_done(index)

    def finish(success: bool) -> None:
        if cleanup is not None:
            try:
                cleanup()
            except Exception:  # noqa: BLE001 - done debe emitirse pase lo que pase
                pass
        if success and failures:
            extra = f" (y {len(failures) - 1} más)" if len(failures) > 1 else ""
            events.done(False, error=failures[0] + extra)
            return
        events.done(success, cancelled=job_cancelled(runner, success))

    events.start(total)
    runner.run_sequential(
        args_list=[c.args for c in commands],
        on_log=on_log,
        on_done=finish,
        on_progress=on_progress,
        on_file_start=on_file_start,
        on_file_done=file_done,
        durations=[c.duration for c in commands],
    )


# Parte del avance global que se le asigna al comando previo de run_ffmpeg_prepared: generar el
# clip del slideshow es lo lento; repetirlo en cada video (sin recodificar) es casi instantáneo.
PREPARE_SHARE = 0.8


def run_ffmpeg_prepared(
    runner,
    prepare: FfmpegCommand,
    commands: list[FfmpegCommand],
    events: JobEvents,
    cleanup=None,
) -> None:
    """
    Emite `start` (total = len(commands): el comando previo no es un elemento) y ejecuta primero
    `prepare` y después `commands` en orden, todo en el hilo del runner. Retorna de inmediato.

    `start` lleva `prepare` = prepare.label (el nombre del paso previo, para mostrarlo como una fila
    propia). Mientras corre `prepare`, `progress` avanza de 0 a PREPARE_SHARE con file_index 0,
    file_progress 0 (ningún elemento empezó) y `prepare_progress` (0..1, el avance del paso previo).
    Después, la misma semántica que run_ffmpeg_commands escalada al resto, sin `prepare_progress`. `cleanup()` se llama siempre antes del `done` (p. ej. borrar el clip temporal);
    si falla, el job termina igual.
    """
    if not commands:
        raise ValueError("No hay nada que procesar.")

    total = len(commands)
    share = PREPARE_SHARE

    def finish(success: bool) -> None:
        if cleanup is not None:
            try:
                cleanup()
            except Exception:  # noqa: BLE001 - done debe emitirse pase lo que pase
                pass
        events.done(success, cancelled=job_cancelled(runner, success))

    state = {"current": 0}

    def on_progress(value: float) -> None:
        current = state["current"]
        events.progress(share + (1 - share) * (current + value) / total, current, value, current, total)

    def on_file_start(index: int) -> None:
        state["current"] = index
        events.progress(share + (1 - share) * index / total, index, 0, index, total)

    def on_file_done(index: int) -> None:
        events.progress(share + (1 - share) * (index + 1) / total, index, 1, index + 1, total)

    def after_prepare(success: bool) -> None:
        # run_sequential vuelve a poner en falso la marca de cancelado: si se canceló justo al
        # terminar el comando previo, hay que verlo ahora o los videos se harían igual.
        if not success or getattr(runner, "was_cancelled", False):
            finish(False)
            return
        events.log("[slideshow] Clip listo; armando cada video...")
        runner.run_sequential(
            args_list=[c.args for c in commands],
            on_log=events.log,
            on_done=finish,
            on_progress=on_progress,
            on_file_start=on_file_start,
            on_file_done=on_file_done,
            durations=[c.duration for c in commands],
        )

    label = prepare.label or "Paso previo"
    events.start(total, prepare=label)
    events.log(f"[{label}] Generando...")
    runner.run(
        args=prepare.args,
        on_log=events.log,
        on_done=after_prepare,
        on_progress=lambda value: events.progress(share * value, 0, 0, 0, total, prepare_progress=value),
        duration=prepare.duration,
    )


def locate_progress(durations: list[float], value: float) -> tuple[int, float, int]:
    """
    Un comando único (Merge) procesa varios elementos seguidos. Dado el avance global
    `value` (0..1) y la duración de cada elemento, devuelve
    (índice del elemento activo, avance de ese elemento 0..1, elementos completados).

    `completed` es el índice activo (todos los anteriores), de modo que al llegar a
    value=1 vale len(durations) - 1: el último elemento se da por completado con `done`.
    """
    total = sum(durations)
    elapsed = value * total

    acc = 0.0
    for i, duration in enumerate(durations):
        if elapsed < acc + duration:
            active, before = i, acc
            break
        acc += duration
    else:
        active, before = len(durations) - 1, total - durations[-1]

    duration = durations[active]
    progress = min((elapsed - before) / duration, 1.0) if duration > 0 else 0.0
    return active, progress, active


def run_ffmpeg_single(
    runner,
    command: FfmpegCommand,
    events: JobEvents,
    item_durations: list[float],
    finalize=None,
) -> None:
    """
    Emite `start` y lanza UN comando que procesa varios elementos (los
    `item_durations`, en orden). Retorna de inmediato; `log`/`progress`/`done`
    llegan después por `events`.

    finalize(success) -> str | None: se ejecuta en el hilo del job, tras ffmpeg y
    ANTES de emitir `done` (p. ej. incrustar capítulos, o borrar la salida
    incompleta). Si devuelve un texto, viaja como `warning`. Si lanza una excepción,
    también se reporta como `warning`: `done` se emite siempre.
    """
    if not item_durations:
        raise ValueError("No hay nada que procesar.")

    total = len(item_durations)

    def on_progress(value: float) -> None:
        active, progress, completed = locate_progress(item_durations, value)
        events.progress(value, active, progress, completed, total)

    def on_done(success: bool) -> None:
        warning = None
        if finalize is not None:
            try:
                warning = finalize(success)
            except Exception as exc:  # noqa: BLE001 - done debe emitirse pase lo que pase
                warning = describe_error(exc)
        events.done(success, cancelled=job_cancelled(runner, success), warning=warning)

    events.start(total)
    runner.run(
        args=command.args,
        on_log=events.log,
        on_done=on_done,
        on_progress=on_progress,
        duration=command.duration,
    )
