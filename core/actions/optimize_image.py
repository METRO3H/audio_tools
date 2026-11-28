"""
core/actions/optimize_image.py
------------------------------
Tool "Optimizar imagen": deja cada imagen por debajo de un peso máximo, con la misma lógica que
Audio→Video usa para su imagen de fondo (util/image_optimizer.py). Cada imagen grande produce
'<nombre>_opt.jpg' junto al original; el original no se toca.

    resolve_optimize_image(opts)  comprueba las entradas y devuelve el plan
    OptimizeImagePlan             qué saldrá de cada imagen (única fuente de rutas de salida)
    OptimizeImageRunner           ejecuta el plan en un hilo y reporta por JobEvents
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from core.filenames import SAFE_PATH_LIMIT, utf16_len
from core.jobs import JobEvents, describe_error
from core.models import OptimizeImageOptions
from util.image_optimizer import SUPPORTED_EXTS, optimize_image, planned_output

# Qué pasará con cada imagen (ver util.image_optimizer.planned_output).
ACTION_SKIP = "skip"          # ya cumple el límite: se usa tal cual
ACTION_REUSE = "reuse"        # ya hay un _opt.jpg que cumple el límite
ACTION_OPTIMIZE = "optimize"  # se genera (o rehace) el _opt.jpg


@dataclass(frozen=True)
class OptimizeImageItem:
    index: int
    path: Path
    size_bytes: int
    action: str
    output: Path
    exists: bool  # la salida ya existe y se sobrescribirá (solo con ACTION_OPTIMIZE)

    @property
    def name(self) -> str:
        return self.path.name


@dataclass(frozen=True)
class OptimizeImagePlan:
    max_bytes: int
    files: list[OptimizeImageItem]

    @property
    def to_optimize(self) -> int:
        return sum(1 for f in self.files if f.action == ACTION_OPTIMIZE)

    def to_dict(self) -> dict:
        """Forma que recibe el frontend (rutas como texto, claves snake_case)."""
        return {
            "max_bytes": self.max_bytes,
            "to_optimize": self.to_optimize,
            "files": [
                {
                    "index": f.index,
                    "name": f.name,
                    "path": str(f.path),
                    "size_bytes": f.size_bytes,
                    "action": f.action,
                    "output": str(f.output),
                    "output_name": f.output.name,
                    "exists": f.exists,
                }
                for f in self.files
            ],
        }


def resolve_optimize_image(opts: OptimizeImageOptions) -> OptimizeImagePlan:
    """
    Plan de la optimización, sin escribir nada. Es un error que una imagen no exista o no tenga
    un formato compatible, que dos imágenes den el mismo _opt.jpg (a.png y a.webp) o que la ruta
    de salida supere el límite seguro de Windows.
    """
    max_bytes = opts.max_bytes
    items: list[OptimizeImageItem] = []
    seen: dict[str, Path] = {}  # salida (sin distinguir mayúsculas) -> imagen que la produce

    for i, raw in enumerate(opts.file_paths):
        path = Path(raw)
        if path.suffix.lower() not in SUPPORTED_EXTS:
            raise ValueError(
                f"«{path.name}» no es una imagen compatible (usa "
                + ", ".join(sorted(SUPPORTED_EXTS)) + ")."
            )
        if not path.is_file():
            raise ValueError(f"No se encontró el archivo «{path.name}».")

        action, output = planned_output(path, max_bytes)

        if action != ACTION_SKIP:
            key = str(output).casefold()
            earlier = seen.get(key)
            if earlier is not None:
                raise ValueError(
                    f"«{earlier.name}» y «{path.name}» darían la misma imagen («{output.name}»). "
                    "Quita una de las dos."
                )
            seen[key] = path

            if utf16_len(str(output)) > SAFE_PATH_LIMIT:
                raise ValueError(
                    f"La ruta de «{output.name}» es demasiado larga para Windows "
                    f"(más de {SAFE_PATH_LIMIT} caracteres). Usa una carpeta más corta."
                )

        exists = action == ACTION_OPTIMIZE and output.exists()
        items.append(OptimizeImageItem(i, path, path.stat().st_size, action, output, exists))

    return OptimizeImagePlan(max_bytes, items)


def _kb(size: int) -> str:
    return f"{size / 1024:.0f} kb"


class OptimizeImageRunner:
    """
    Ejecuta un OptimizeImagePlan en un hilo. La cancelación se revisa entre imágenes (Pillow no
    se puede interrumpir a mitad de una). Una imagen que falla no detiene las demás: al final el
    job termina con success=false y el error dice cuáles fallaron.
    """

    def __init__(self, optimize: Callable[[Path, int], Path] = optimize_image):
        self._optimize = optimize
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        self._cancelled.set()

    @property
    def was_cancelled(self) -> bool:
        return self._cancelled.is_set()

    def run(self, plan: OptimizeImagePlan, events: JobEvents) -> threading.Thread:
        """Emite `start` y arranca el hilo; retorna de inmediato (el hilo, para los tests)."""
        if not plan.files:
            raise ValueError("No hay nada que procesar.")
        self._cancelled.clear()
        events.start(len(plan.files))
        thread = threading.Thread(target=self._worker, args=(plan, events), daemon=True)
        thread.start()
        return thread

    def _worker(self, plan: OptimizeImagePlan, events: JobEvents) -> None:
        started = time.monotonic()
        total = len(plan.files)
        failed: list[str] = []
        oversize: list[str] = []
        cancelled = False  # solo si quedaron imágenes sin procesar (cancelar al final = éxito)

        try:
            for item in plan.files:
                if self._cancelled.is_set():
                    cancelled = True
                    break
                i = item.index
                events.progress(i / total, i, 0, i, total)

                if item.action == ACTION_SKIP:
                    events.log(f"«{item.name}» pesa {_kb(item.size_bytes)}: se usa tal cual.")
                elif item.action == ACTION_REUSE:
                    events.log(f"«{item.name}»: ya existe «{item.output.name}», se reutiliza.")
                else:
                    try:
                        output = self._optimize(item.path, plan.max_bytes)
                        size = output.stat().st_size
                    except Exception as exc:  # noqa: BLE001 - se reporta y se sigue con el resto
                        failed.append(item.name)
                        events.log(f"[error] «{item.name}»: {describe_error(exc)}")
                        continue
                    events.log(f"«{item.name}» ({_kb(item.size_bytes)}) → «{output.name}» ({_kb(size)}).")
                    if size > plan.max_bytes:
                        oversize.append(f"«{output.name}» ({_kb(size)})")

                events.progress((i + 1) / total, i, 1, i + 1, total)
        except Exception as exc:  # noqa: BLE001 - done debe emitirse pase lo que pase
            failed.append(describe_error(exc))

        elapsed = time.monotonic() - started
        warning = None
        if oversize:
            warning = (
                f"No se pudo bajar de {_kb(plan.max_bytes)}: " + ", ".join(oversize)
                + ". Se dejó la versión más liviana lograda."
            )

        if cancelled:
            events.done(False, cancelled=True, warning=warning, elapsed=elapsed)
        elif failed:
            events.done(
                False,
                error="No se pudieron optimizar: " + ", ".join(f"«{n}»" for n in failed) + ".",
                warning=warning,
                elapsed=elapsed,
            )
        else:
            events.done(True, warning=warning, elapsed=elapsed)
