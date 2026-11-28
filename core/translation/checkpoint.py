"""
core/translation/checkpoint.py
------------------------------
Punto de reanudación de la traducción de un .srt: lo que ya se tradujo, bloque por bloque, para
que un corte (red, mediador caído, app cerrada, cancelar) no obligue a empezar el archivo de cero.

Vive junto a la salida, como ``<salida>.srt.partial.json``, y se borra al escribir el .srt final.
Se guarda tras cada bloque (escritura atómica: un corte a mitad de guardado no lo corrompe).

Solo se reanuda con la MISMA traducción: el checkpoint guarda dos huellas.

- ``queue_key``: lo que entra a generar work_info y título (prompt base, glosario, título y
  publisher crudos, modelo). Si coincide, la cola reutiliza el work_info y el título del intento
  anterior en vez de pedirlos otra vez al modelo — sin eso el system prompt saldría distinto (el
  modelo no es determinista) y ningún archivo podría reanudarse.
- ``file_key``: el system prompt final, el modelo, el idioma de origen, el tamaño de bloque y el
  contenido del .srt de entrada. Si algo cambió, mezclar bloques de dos traducciones daría un
  archivo inconsistente: se empieza de cero.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

SUFFIX = ".partial.json"
VERSION = 1


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()


def queue_key(base_prompt: str, glossary: str, raw_title: str, raw_publisher_info: str, model: str) -> str:
    return _digest(base_prompt, glossary, raw_title.strip(), raw_publisher_info.strip(), model)


def file_key(system_prompt: str, model: str, source_language: str, block_size: int, input_text: str) -> str:
    return _digest(system_prompt, model, source_language, block_size, input_text)


def path_for(output_srt: Path) -> Path:
    output_srt = Path(output_srt)
    return output_srt.with_name(output_srt.name + SUFFIX)


@dataclass
class Checkpoint:
    queue_key: str
    file_key: str
    work_info: str
    title: str
    blocks_done: int
    translated: list[dict] = field(default_factory=list)  # [{"id": int, "text": str}]
    context: str = ""
    version: int = VERSION


def load(path: Path) -> Checkpoint | None:
    """El checkpoint de `path`, o None si no hay (o está roto / es de otra versión)."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        cp = Checkpoint(**raw)
    except (OSError, ValueError, TypeError):
        return None
    if cp.version != VERSION or not isinstance(cp.blocks_done, int) or cp.blocks_done < 0:
        return None
    if not all(isinstance(t, dict) and isinstance(t.get("id"), int) and isinstance(t.get("text"), str)
               for t in cp.translated):
        return None
    return cp


def save(path: Path, cp: Checkpoint) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(asdict(cp), ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def discard(path: Path) -> None:
    try:
        Path(path).unlink()
    except FileNotFoundError:
        pass
