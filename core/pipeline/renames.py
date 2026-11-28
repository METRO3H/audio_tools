"""
core/pipeline/renames.py
------------------------
La lógica pura del paso «Traducir nombres» del pipeline (sin modelo ni hilos: eso lo hace el
runner con la tool de nombres de archivo).

El paso va PRIMERO y renombra, en su lugar, todos los archivos y carpetas de la carpeta base (y
de sus subcarpetas), salvo las carpetas que usan las fuentes y las de la convención (audios,
SEあり...): la próxima ejecución tiene que poder encontrarlas por su nombre. Trabaja por
**nombre** (stem, sin distinguir mayúsculas), no por archivo: `audios/se/トラック1.wav` y
`audios/noSe/トラック1.wav` son el mismo nombre, se traducen UNA vez y los dos reciben el mismo
nombre nuevo. Así no se rompe el emparejamiento por key de los pasos siguientes.

    scan(base)                       todos los archivos y carpetas de la carpeta base
    protected_dirs(base, folders)    las carpetas que no se renombran
    groups(files, dirs)              los nombres distintos, cada uno con sus rutas
    translation_entries(gs, detect)  las filas para la tool (FilenamesOptions.files) de los que
                                     hay que traducir
    proposals(gs, translated)        qué nombre nuevo recibe cada uno, con sus conflictos
    rename_pairs(gs, accepted)       [(ruta, nombre nuevo con extensión)] para apply_renames
    final_paths(base, renamed, ps)   dónde quedó cada ruta (también si cambió una carpeta de arriba)
    remap_sources(sources, mapping)  las fuentes de la ejecución con las rutas nuevas
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

from core.filenames import sanitize_name
from core.pipeline.registry import file_key
from core.pipeline.sources import VARIANT_FOLDERS

# Carpetas que nunca se renombran: las reglas de las fuentes las buscan por su nombre.
_CONVENTION_FOLDERS = ("audios", "images", "videos", "transcriptions") + tuple(
    f for folders in VARIANT_FOLDERS.values() for f in folders
)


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


def scan(base: str | Path) -> tuple[list[str], list[str]]:
    """(archivos, carpetas) de la carpeta base y sus subcarpetas, sin ella misma."""
    files, dirs = [], []
    for p in sorted(Path(base).rglob("*"), key=lambda p: str(p).casefold()):
        (dirs if p.is_dir() else files).append(str(p))
    return files, dirs


def protected_dirs(base: str | Path, folders) -> set[str]:
    """
    Las carpetas (rutas absolutas, casefold) que no se renombran: las de las fuentes (`folders`,
    relativas a la base) y las de la convención, cada una con las carpetas que la contienen.
    """
    base = Path(base)
    out: set[str] = set()
    for rel in [*folders, *_CONVENTION_FOLDERS]:
        if not rel:
            continue
        p = base / rel
        while p != base and base in p.parents:
            out.add(str(p).casefold())
            p = p.parent
    return out


def groups(paths: list[str], dirs=()) -> list[dict]:
    """
    [{"key", "stem", "paths", "is_dir"}] — un grupo por nombre (stem sin distinguir mayúsculas). Las
    carpetas van en grupos propios (key "dir:<nombre>"), por su nombre completo.
    """
    by_key: dict[str, dict] = {}
    for path in paths:
        key = file_key(path)
        group = by_key.setdefault(key, {"key": key, "stem": Path(path).stem, "paths": [], "is_dir": False})
        group["paths"].append(path)
    for path in dirs:
        name = Path(path).name
        key = "dir:" + name.casefold()
        group = by_key.setdefault(key, {"key": key, "stem": name, "paths": [], "is_dir": True})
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
            "is_dir": g.get("is_dir", False),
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
        suffix = "" if g.get("is_dir") else Path(g["paths"][0]).suffix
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
        rows.append({"key": g["key"], "old": g["stem"], "new": new, "is_dir": g.get("is_dir", False),
                     "files": [Path(p).name for p in g["paths"]], "conflict": None})

    old_keys = {g["key"] for g in gs}
    by_new: dict[tuple, int] = {}
    for row in rows:
        k = (row["is_dir"], row["new"].casefold())
        by_new[k] = by_new.get(k, 0) + 1
    paths_by_key = {g["key"]: g["paths"] for g in gs}

    for row in rows:
        new_cf = row["new"].casefold()
        new_key = ("dir:" + new_cf) if row["is_dir"] else new_cf
        if not row["new"] or row["new"] in (".", "..") or Path(row["new"]).name != row["new"]:
            row["conflict"] = "El nombre traducido no es válido."
        elif by_new[(row["is_dir"], new_cf)] > 1:
            row["conflict"] = f"Otro nombre también se traduce como «{row['new']}»."
        elif new_key != row["key"] and new_key in old_keys:
            row["conflict"] = f"Ya hay otro {'carpeta' if row['is_dir'] else 'archivo'} que se llama «{row['new']}»."
        else:
            for path in paths_by_key[row["key"]]:
                p = Path(path)
                target = p.parent / (row["new"] if row["is_dir"] else f"{row['new']}{p.suffix}")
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
            pairs.append((path, new if g.get("is_dir") else f"{new}{Path(path).suffix}"))
    return pairs


def final_paths(base: str | Path, renamed: list[dict], paths) -> dict[str, str]:
    """
    {ruta vieja casefold: ruta final} de las `paths` que cambiaron. `renamed` es lo que devolvió
    apply_renames ([{old, new}]); como renombra primero lo de adentro, el `new` de un archivo puede
    estar bajo el nombre VIEJO de su carpeta: aquí se arma la ruta con todos los nombres nuevos.
    """
    base = Path(base)
    names = {str(Path(r["old"])).casefold(): Path(r["new"]).name for r in renamed}
    out = {}
    for path in paths:
        p = Path(path)
        try:
            rel = p.relative_to(base)
        except ValueError:
            continue
        orig, cur = base, base
        for part in rel.parts:
            orig = orig / part
            cur = cur / names.get(str(orig).casefold(), part)
        if str(cur) != str(p):
            out[str(p).casefold()] = str(cur)
    return out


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
