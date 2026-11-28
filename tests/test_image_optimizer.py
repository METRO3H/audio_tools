"""util/image_optimizer: caracterización de optimize_image (lo que ya usa Audio→Video)."""
import os

from PIL import Image

from util import image_optimizer
from util.image_optimizer import MAX_BYTES, optimize_image


def noisy_png(path, size=(900, 900)):
    """PNG con ruido: pesa bastante más de 200 kb y no se comprime solo."""
    img = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    img.save(path, "PNG")
    return path


def small_png(path):
    Image.new("RGB", (10, 10), (200, 10, 10)).save(path, "PNG")
    return path


# ── Caracterización (comportamiento previo, sin cambios) ─────────────────────


def test_a_small_image_is_returned_as_is_and_nothing_is_written(tmp_path):
    src = small_png(tmp_path / "cover.png")
    assert optimize_image(src) == src
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cover.png"]


def test_a_big_image_produces_a_jpg_next_to_it_under_the_limit(tmp_path):
    src = noisy_png(tmp_path / "cover.png")
    assert src.stat().st_size > MAX_BYTES

    out = optimize_image(src)

    assert out == tmp_path / "cover_opt.jpg"
    assert out.stat().st_size <= MAX_BYTES
    assert src.exists()  # el original no se toca
    with Image.open(out) as img:
        assert img.format == "JPEG"


def test_an_existing_small_enough_opt_is_reused_without_rewriting_it(tmp_path):
    src = noisy_png(tmp_path / "cover.png")
    opt = tmp_path / "cover_opt.jpg"
    opt.write_bytes(b"ya optimizada")

    assert optimize_image(src) == opt
    assert opt.read_bytes() == b"ya optimizada"


def test_an_existing_opt_that_is_too_big_is_rewritten(tmp_path):
    src = noisy_png(tmp_path / "cover.png")
    opt = tmp_path / "cover_opt.jpg"
    opt.write_bytes(b"x" * (MAX_BYTES + 1))

    assert optimize_image(src) == opt
    assert opt.stat().st_size <= MAX_BYTES


# ── Límite configurable y plan (nuevo; el valor por defecto no cambia) ───────


def test_the_default_limit_is_still_200_kb():
    assert MAX_BYTES == 200 * 1024


def test_a_custom_limit_decides_whether_to_optimize(tmp_path):
    src = noisy_png(tmp_path / "cover.png", size=(300, 300))
    size = src.stat().st_size

    assert optimize_image(src, max_bytes=size) == src  # justo en el límite: no hace falta
    out = optimize_image(src, max_bytes=size // 4)
    assert out == tmp_path / "cover_opt.jpg"
    assert out.stat().st_size <= size // 4


def test_planned_output_matches_what_optimize_image_does(tmp_path):
    small = small_png(tmp_path / "a.png")
    big = noisy_png(tmp_path / "b.png")
    reused = noisy_png(tmp_path / "c.png")
    (tmp_path / "c_opt.jpg").write_bytes(b"ok")

    assert image_optimizer.planned_output(small) == ("skip", small)
    assert image_optimizer.planned_output(big) == ("optimize", tmp_path / "b_opt.jpg")
    assert image_optimizer.planned_output(reused) == ("reuse", tmp_path / "c_opt.jpg")

    for path in (small, big, reused):
        _, expected = image_optimizer.planned_output(path)
        assert optimize_image(path) == expected


def test_planned_output_has_no_side_effects(tmp_path):
    noisy_png(tmp_path / "b.png")
    image_optimizer.planned_output(tmp_path / "b.png")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b.png"]


def test_the_module_keeps_its_public_names():
    for name in ("MAX_BYTES", "SUPPORTED_EXTS", "needs_optimization", "optimize_image"):
        assert hasattr(image_optimizer, name)
