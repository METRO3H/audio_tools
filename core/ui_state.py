"""
Preferencias de la interfaz que sobreviven al cerrar la app (las opciones de cada tool).

El frontend las guardaba solo en localStorage, pero pywebview arranca WebView2 en modo privado
y sirve la UI desde un puerto al azar: cada apertura era un "sitio" nuevo y sin datos, así que no
quedaba nada de la vez anterior. Ahora el archivo JSON de acá es la copia que dura; localStorage
queda como caché de la sesión (ver frontend/src/shared/services/persistentConfig.js).

Formato: { "<clave>": { ...lo que guarda esa tool... }, ... }, con las mismas claves que
localStorage ("transcribe_config", "translate_srt_local"...).
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

# Clave de una tool: minúsculas, dígitos y guiones bajos (como las de persisted()).
_KEY_RE = re.compile(r"^[a-z0-9_]{1,64}$")
# Tope por valor: son unas pocas opciones; algo más grande es un error, no una preferencia.
MAX_VALUE_BYTES = 64 * 1024


class UiStateStore:
    """Lee y escribe el JSON de preferencias. Seguro entre hilos (pywebview llama desde varios)."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        # Último número de secuencia aplicado por clave: un guardado viejo que llegue tarde (las
        # llamadas de pywebview no tienen orden garantizado) no pisa uno más nuevo.
        self._last_seq: dict[str, int] = {}

    def load(self) -> dict[str, dict]:
        """Todo lo guardado. Un archivo ausente, ilegible o corrupto se trata como vacío."""
        with self._lock:
            return self._read()

    def save(self, key: str, value: dict, seq: int | None = None) -> bool:
        """
        Guarda `value` bajo `key`. Devuelve False si se descartó por llegar tarde (`seq` menor o
        igual al último aplicado para esa clave). Lanza ValueError si la clave o el valor no valen.
        """
        if not isinstance(key, str) or not _KEY_RE.match(key):
            raise ValueError(f"Clave de preferencias inválida: {key!r}")
        if not isinstance(value, dict):
            raise ValueError("Las preferencias de una tool deben ser un objeto")
        encoded = json.dumps(value, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > MAX_VALUE_BYTES:
            raise ValueError(f"Preferencias demasiado grandes para {key!r}")
        if seq is not None and (isinstance(seq, bool) or not isinstance(seq, int)):
            raise ValueError("seq debe ser un entero")

        with self._lock:
            if seq is not None:
                if seq <= self._last_seq.get(key, -1):
                    return False
                self._last_seq[key] = seq
            data = self._read()
            data[key] = json.loads(encoded)
            self._write(data)
            return True

    # ── Interno ──────────────────────────────────────────────────────────────

    def _read(self) -> dict[str, dict]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {k: v for k, v in raw.items() if isinstance(k, str) and _KEY_RE.match(k) and isinstance(v, dict)}

    def _write(self, data: dict[str, dict]) -> None:
        # Escritura atómica: si la app se cierra a mitad, queda el archivo anterior entero.
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)
