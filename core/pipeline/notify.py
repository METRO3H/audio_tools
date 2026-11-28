"""
core/pipeline/notify.py
-----------------------
Aviso al usuario cuando un paso del pipeline falla: hace parpadear la ventana en la barra de tareas
(hasta que se le da el foco) y suena el sonido de error del sistema. Sin dependencias: ctypes.

Es best-effort: fuera de Windows, o si no se encuentra la ventana, no hace nada (el aviso dentro
de la app, audiotools:pipeline:alert, llega igual).
"""

from __future__ import annotations

import ctypes
import sys

_FLASHW_ALL = 0x03
_FLASHW_TIMERNOFG = 0x0C
_MB_ICONHAND = 0x10


class _FLASHWINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("hwnd", ctypes.c_void_p),
        ("dwFlags", ctypes.c_uint),
        ("uCount", ctypes.c_uint),
        ("dwTimeout", ctypes.c_uint),
    ]


def find_window(title: str) -> int | None:
    if sys.platform != "win32":
        return None
    hwnd = ctypes.windll.user32.FindWindowW(None, title)
    return hwnd or None


def flash_and_beep(hwnd: int | None) -> bool:
    """True si se pudo pedir el parpadeo (el sonido se intenta siempre en Windows)."""
    if sys.platform != "win32":
        return False
    user32 = ctypes.windll.user32
    try:
        user32.MessageBeep(_MB_ICONHAND)
    except Exception:  # noqa: BLE001
        pass
    if not hwnd:
        return False
    info = _FLASHWINFO(ctypes.sizeof(_FLASHWINFO), hwnd, _FLASHW_ALL | _FLASHW_TIMERNOFG, 0, 0)
    try:
        user32.FlashWindowEx(ctypes.byref(info))
    except Exception:  # noqa: BLE001
        return False
    return True
