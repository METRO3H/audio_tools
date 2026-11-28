"""
core/pipeline/renames.py
------------------------
La lógica pura del paso «Traducir nombres» del pipeline (sin modelo ni hilos: eso lo hace el
runner con la tool de nombres de archivo).

El paso va PRIMERO y renombra, en su lugar, los archivos que tomaron las fuentes. Trabaja por
**nombre** (stem, sin distinguir mayúsculas), no por archivo: `audios/se/トラック1.wav` y
`audios/noSe/トラック1.wav` son el mismo nombre, se traducen UNA vez y los dos reciben el mismo
nombre nuevo. Así no se rompe el emparejamiento por key de los pasos siguientes.

    groups(paths)                    los nombres distintos, cada uno con sus archivos
    translation_entries(gs, detect)  las filas para la tool (FilenamesOptions.files) de los que
                                     hay que traducir
    proposals(gs, translated)        qué nombre nuevo recibe cada uno, con sus conflictos
    rename_pairs(gs, accepted)       [(ruta, nombre nuevo con extensión)] para apply_renames
    remap_sources(sources, mapping)  las fuentes de la ejecución con las rutas nuevas
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

from core.filenames import sanitize_name
from core.pipeline.registry import file_key


def source_paths(sources: dict) -> list[str]:
    """Las rutas de todas las fuentes de una ejecución (run["sources"]), sin repetir, en orden."""
    seen: set[str] = set()
    out: list[str] = []
    for src in sources.values():
        for art in src.get("artifacts", []):
            path = art["path"]
            if path.casefold() not in seen:
                seen.add(path.casefold())
                out.append(path)
    return out


def groups(paths: list[str]) -> list[dict]:
    """[{"key", "stem", "paths"}] — un grupo por nombre (stem sin distinguir mayúsculas)."""
    by_key: dict[str, dict] = {}
    for path in paths:
        key = file_key(path)
        group = by_key.setdefault(key, {"key": key, "stem": Path(path).stem, "paths": []})
        group["paths"].append(path)
    return list(by_key.values())


# Kana, kanji (y extensiones), katakana de ancho medio y hangul.
_CJK = re.compile(
    "[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f"
    "\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]"
)


def needs_translation(stem: str) -> bool:
    """
    ¿Hay que traducir este nombre? Solo si tiene escritura japonesa, china o coreana. No se usa el
    detector de idioma (el de la tool sola): con textos tan cortos confunde nombres en inglés con
    francés o estonio ("0_Prologue"), y renombrarlos rompería el emparejamiento entre variantes.
    """
    return bool(_CJK.search(stem))


def translation_entries(gs: list[dict], detect: Callable[[str], str | None] | None = None) -> list[dict]:
    """
    Las filas para la tool de nombres (la forma de scan_filenames_folder) de los grupos que hay que
    traducir: una por grupo, con su primer archivo como representante. `detect` (opcional) solo
    llena detected_lang, informativo.
    """
    entries = []
    for g in gs:
        if not needs_translation(g["stem"]):
            continue
        first = Path(g["paths"][0])
        entries.append({
            "path": str(first),
            "relative_path": first.name,
            "name": first.name,
            "is_dir": False,
            "detected_lang": detect(g["stem"]) if detect else None,
            "needs_translation": True,
        })
    return entries


def translated_stems(gs: list[dict], result: list[dict]) -> dict[str, str]:
    """{key: stem traducido} a partir de lo que devolvió la tool (translated_name lleva la extensión)."""
    by_path = {f["path"].casefold(): f for f in result or []}
    out = {}
    for g in gs:
        row = by_path.get(g["paths"][0].casefold())
        if row is None:
            continue
        name = str(row.get("translated_name") or "")
        suffix = Path(g["paths"][0]).suffix
        if suffix and name.lower().endswith(suffix.lower()):
            name = name[: -len(suffix)]
        out[g["key"]] = name
    return out


def _clean(stem: str) -> str:
    return sanitize_name(str(stem or "")).strip()


def proposals(gs: list[dict], new_stems: dict[str, str]) -> list[dict]:
    """
    [{"key", "old", "new", "files", "conflict"}] para cada grupo con un nombre nuevo distinto del
    actual. `conflict` (texto o None) dice por qué NO se puede renombrar sin romper algo:
      - el nombre quedó vacío o no es válido;
      - dos nombres distintos se traducen igual (se mezclarían al emparejar por key);
      - el nombre nuevo es el de otro archivo de las fuentes, o ya existe en esa carpeta.
    """
    rows = []
    for g in gs:
        if g["key"] not in new_stems:
            continue
        new = _clean(new_stems[g["key"]])
        if new == g["stem"]:
            continue
        rows.append({"key": g["key"], "old": g["stem"], "new": new,
                     "files": [Path(p).name for p in g["paths"]], "conflict": None})

    old_keys = {g["key"] for g in gs}
    by_new: dict[str, int] = {}
    for row in rows:
        by_new[row["new"].casefold()] = by_new.get(row["new"].casefold(), 0) + 1
    paths_by_key = {g["key"]: g["paths"] for g in gs}

    for row in rows:
        new_cf = row["new"].casefold()
        if not row["new"] or row["new"] in (".", "..") or Path(row["new"]).name != row["new"]:
            row["conflict"] = "El nombre traducido no es válido."
        elif by_new[new_cf] > 1:
            row["conflict"] = f"Otro nombre también se traduce como «{row['new']}»."
        elif new_cf != row["key"] and new_cf in old_keys:
            row["conflict"] = f"Ya hay otro archivo que se llama «{row['new']}»."
        else:
            for path in paths_by_key[row["key"]]:
                p = Path(path)
                target = p.parent / f"{row['new']}{p.suffix}"
                if target.exists() and not _same_file(target, p):
                    row["conflict"] = f"Ya existe «{target.name}» en {p.parent.name}."
                    break
    return rows


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def rename_pairs(gs: list[dict], accepted: dict[str, str]) -> list[tuple[str, str]]:
    """[(ruta, nombre nuevo con su extensión)] de cada archivo de los grupos aceptados ({key: stem})."""
    pairs = []
    for g in gs:
        new = accepted.get(g["key"])
        if not new:
            continue
        for path in g["paths"]:
            pairs.append((path, f"{new}{Path(path).suffix}"))
    return pairs


def remap_sources(sources: dict, mapping: dict[str, str]) -> dict:
    """Las fuentes con las rutas renombradas ({ruta vieja casefold: ruta nueva}) y su key nueva."""
    out = {}
    for sid, src in sources.items():
        arts = []
        for art in src.get("artifacts", []):
            new = mapping.get(art["path"].casefold())
            arts.append({**art, "path": new, "key": file_key(new)} if new else dict(art))
        out[sid] = {**src, "artifacts": arts}
    return out
