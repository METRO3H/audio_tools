"""
core/pipeline/store.py
----------------------
Plantillas y ejecuciones del pipeline en disco (config.PIPELINES_DIR, dentro de user_data/, que git
ignora):

    templates/<id>.json   una plantilla (ver model.py)
    runs/<run_id>.json    el estado de una ejecución (ver runner.py); se guardan las últimas MAX_RUNS

Escritura atómica (archivo temporal + replace): si la app se cierra a mitad, queda el anterior.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

MAX_RUNS = 30
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def _check_id(ident: str, what: str) -> str:
    if not isinstance(ident, str) or not _ID_RE.match(ident):
        raise ValueError(f"El id de {what} no es válido: {ident!r}")
    return ident


class PipelineStore:
    def __init__(self, root: Path):
        self._root = Path(root)
        self._lock = threading.Lock()

    @property
    def _templates(self) -> Path:
        return self._root / "templates"

    @property
    def _runs(self) -> Path:
        return self._root / "runs"

    def _write(self, path: Path, data: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with self._lock:
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)

    @staticmethod
    def _read(path: Path) -> dict | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    # ── Plantillas ─────────────────────────────────────────────────────────────

    def list_templates(self) -> list[dict]:
        if not self._templates.is_dir():
            return []
        out = []
        for path in self._templates.glob("*.json"):
            data = self._read(path)
            if data and isinstance(data.get("id"), str):
                out.append({"id": data["id"], "name": data.get("name", data["id"]), "updated_at": path.stat().st_mtime})
        return sorted(out, key=lambda t: t["name"].casefold())

    def get_template(self, template_id: str) -> dict | None:
        return self._read(self._templates / f"{_check_id(template_id, 'plantilla')}.json")

    def save_template(self, template: dict) -> None:
        self._write(self._templates / f"{_check_id(template['id'], 'plantilla')}.json", template)

    def delete_template(self, template_id: str) -> bool:
        path = self._templates / f"{_check_id(template_id, 'plantilla')}.json"
        if not path.exists():
            return False
        path.unlink()
        return True

    # ── Ejecuciones ────────────────────────────────────────────────────────────

    def save_run(self, run: dict) -> None:
        self._write(self._runs / f"{_check_id(run['run_id'], 'ejecución')}.json", run)
        self._prune()

    def get_run(self, run_id: str) -> dict | None:
        return self._read(self._runs / f"{_check_id(run_id, 'ejecución')}.json")

    def list_runs(self) -> list[dict]:
        if not self._runs.is_dir():
            return []
        out = []
        for path in sorted(self._runs.glob("*.json"), reverse=True):
            data = self._read(path)
            if not data:
                continue
            out.append({
                "run_id": data.get("run_id"),
                "name": (data.get("template") or {}).get("name", ""),
                "base_folder": data.get("base_folder", ""),
                "state": data.get("state"),
                "created_at": data.get("created_at"),
                "finished_at": data.get("finished_at"),
            })
        return out

    def _prune(self) -> None:
        runs = sorted(self._runs.glob("*.json"))
        for old in runs[:-MAX_RUNS]:
            try:
                old.unlink()
            except OSError:
                pass
