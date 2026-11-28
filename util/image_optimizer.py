from pathlib import Path

from PIL import Image

MAX_BYTES = 200 * 1024  # 200 kb

SUPPORTED_EXTS = {'.jpg', '.jpeg', '.png', '.webp'}

OPT_SUFFIX = "_opt"


def needs_optimization(image_path: Path, max_bytes: int = MAX_BYTES) -> bool:
    return image_path.stat().st_size > max_bytes


def optimized_path(image_path: Path) -> Path:
    """Dónde queda la versión optimizada: junto al original, '<nombre>_opt.jpg'."""
    return image_path.parent / f"{image_path.stem}{OPT_SUFFIX}.jpg"


def planned_output(image_path: Path, max_bytes: int = MAX_BYTES) -> tuple[str, Path]:
    """
    Qué haría optimize_image con esta imagen, sin escribir nada:
        ("skip", original)      ya pesa max_bytes o menos: se usa tal cual
        ("reuse", _opt.jpg)     ya existe una versión optimizada que cumple el límite
        ("optimize", _opt.jpg)  hay que generarla (o rehacerla, si la que hay pesa de más)
    Es la única fuente de esa decisión: optimize_image la usa para no divergir del plan.
    """
    if not needs_optimization(image_path, max_bytes):
        return "skip", image_path

    opt_path = optimized_path(image_path)
    if opt_path.exists() and opt_path.stat().st_size <= max_bytes:
        return "reuse", opt_path
    return "optimize", opt_path


def optimize_image(image_path: Path, max_bytes: int = MAX_BYTES) -> Path:
    """
    Si image_path supera `max_bytes` (por defecto 200 kb), genera un archivo optimizado junto al
    original con el sufijo '_opt.jpg' y lo devuelve.
    Si no supera el límite, devuelve image_path sin modificar.
    Soporta: jpg, jpeg, png, webp.

    Si ni reduciendo calidad y tamaño se llega al límite, devuelve igual el '_opt.jpg' (el más
    pequeño que se pudo lograr): quien llama puede comprobar su peso.
    """
    action, opt_path = planned_output(image_path, max_bytes)
    if action != "optimize":
        return opt_path

    img = Image.open(image_path).convert("RGB")

    # Paso 1: reducir calidad
    for quality in range(85, 5, -10):
        img.save(opt_path, "JPEG", quality=quality, optimize=True)
        if opt_path.stat().st_size <= max_bytes:
            return opt_path

    # Paso 2: reducir dimensiones
    w, h = img.size
    while w > 50:
        w = int(w * 0.8)
        h = int(h * 0.8)
        resized = img.resize((max(w, 1), max(h, 1)), Image.LANCZOS)
        resized.save(opt_path, "JPEG", quality=60, optimize=True)
        if opt_path.stat().st_size <= max_bytes:
            return opt_path

    return opt_path
