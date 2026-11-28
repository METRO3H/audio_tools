"""
core/actions/slideshow.py
-------------------------
El fondo "slideshow" de Audio→Video: las imágenes se suceden con un fundido suave y, mientras se ve
cada una, un zoom lento con un leve desplazamiento (efecto Ken Burns).

Para que no tarde una eternidad con audios de una hora, el slideshow NO se codifica a lo largo de
todo el audio: se genera UNA vez un clip corto que recorre todas las imágenes y vuelve a la primera
sin corte visible (un loop), y después cada video repite ese clip hasta cubrir su audio, sin
recodificar (`-stream_loop -1 ... -c:v copy`). El clip es el mismo para todos los audios.

Cómo queda el loop sin salto: se arma la secuencia S1 … SN S1 (la primera imagen otra vez al final)
con fundidos entre cada par, y se recorta desde T (la duración del fundido) hasta N·(D−T)+T. El
primer y el último cuadro son el mismo: S1 en su segundo T, sin fundido.

    loop_duration(n, D, T) = n·(D − T)
    build_loop_args(...)   los argumentos de ffmpeg que generan el clip
    build_mux_args(...)    los de cada video: clip en loop + audio
"""

from __future__ import annotations

from pathlib import Path

FIT_MODES = ("blur", "crop")

# Zoom total a lo largo de cada imagen (1.0 → 1.0 + ZOOM): sutil a propósito.
ZOOM = 0.10
# zoompan redondea la posición a píxeles enteros: trabajar sobre la imagen al doble de tamaño hace
# que el movimiento se vea suave en vez de "a saltitos".
_OVERSAMPLE = 2
# Un keyframe por segundo: al cortar el clip copiado al largo del audio, el video se pasa como
# mucho un segundo (con -c:v copy solo se puede cortar en keyframes).
_GOP_SECONDS = 1


def loop_duration(count: int, slide_seconds: float, transition_seconds: float) -> float:
    return count * (slide_seconds - transition_seconds)


def _size(resolution: str) -> tuple[int, int]:
    w, h = resolution.lower().split("x")
    return int(w), int(h)


def _motion(index: int, frames: int, motion: bool) -> tuple[str, str, str]:
    """(z, x, y) de zoompan para la imagen `index`: zoom lento y el paneo alterna de dirección."""
    if not motion:
        return "1", "0", "0"
    progress = f"(on/{max(frames - 1, 1)})"
    z = f"1+{ZOOM}*{progress}"
    free_x = "(iw-iw/zoom)"
    free_y = "(ih-ih/zoom)"
    pattern = index % 4
    if pattern == 0:      # hacia la derecha
        x, y = f"{free_x}*{progress}", f"{free_y}/2"
    elif pattern == 1:    # hacia la izquierda
        x, y = f"{free_x}*(1-{progress})", f"{free_y}/2"
    elif pattern == 2:    # hacia abajo
        x, y = f"{free_x}/2", f"{free_y}*{progress}"
    else:                 # hacia arriba
        x, y = f"{free_x}/2", f"{free_y}*(1-{progress})"
    return z, x, y


def build_filter(
    count: int,
    resolution: str,
    fps: int,
    slide_seconds: float,
    transition_seconds: float,
    motion: bool = True,
    fit: str = "blur",
) -> str:
    """El filter_complex del clip; las entradas 0..count-1 son las imágenes, en orden. Salida [out]."""
    if count < 1:
        raise ValueError("El slideshow necesita al menos una imagen.")
    w, h = _size(resolution)
    big_w, big_h = w * _OVERSAMPLE, h * _OVERSAMPLE
    frames = round(slide_seconds * fps)
    parts: list[str] = []

    for i in range(count):
        # 1) La imagen ocupando todo el cuadro: recortada, o entera sobre un fondo difuminado de sí misma.
        if fit == "crop":
            parts.append(
                f"[{i}:v]scale={big_w}:{big_h}:force_original_aspect_ratio=increase,"
                f"crop={big_w}:{big_h},setsar=1[f{i}]"
            )
        else:
            parts.append(
                f"[{i}:v]split[a{i}][b{i}];"
                f"[a{i}]scale={big_w}:{big_h}:force_original_aspect_ratio=increase,crop={big_w}:{big_h},"
                f"gblur=sigma=40[bg{i}];"
                f"[b{i}]scale={big_w}:{big_h}:force_original_aspect_ratio=decrease[fg{i}];"
                f"[bg{i}][fg{i}]overlay=(W-w)/2:(H-h)/2,setsar=1[f{i}]"
            )
        # 2) Zoom/paneo: un cuadro de entrada → `frames` cuadros de salida al tamaño final.
        z, x, y = _motion(i, frames, motion)
        parts.append(
            f"[f{i}]zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={w}x{h}:fps={fps},"
            # xfade exige un frame rate constante y declarado: se fija después del recorte.
            f"trim=end_frame={frames},setpts=PTS-STARTPTS,fps={fps},format=yuv420p[s{i}]"
        )

    # La primera imagen se usa dos veces (al principio y al cerrar el loop).
    parts.append("[s0]split[s0a][s0z]")
    sequence = ["s0a"] + [f"s{i}" for i in range(1, count)] + ["s0z"]

    step = slide_seconds - transition_seconds
    current = sequence[0]
    for k, nxt in enumerate(sequence[1:], start=1):
        label = f"x{k}"
        parts.append(
            f"[{current}][{nxt}]xfade=transition=fade:duration={transition_seconds:g}:offset={k * step:g}[{label}]"
        )
        current = label

    length = loop_duration(count, slide_seconds, transition_seconds)
    parts.append(
        f"[{current}]trim=start={transition_seconds:g}:duration={length:g},setpts=PTS-STARTPTS[out]"
    )
    return ";".join(parts)


def build_loop_args(
    images: list[Path],
    output: Path,
    resolution: str,
    fps: int,
    slide_seconds: float,
    transition_seconds: float,
    motion: bool,
    fit: str,
    video_args: list[str],
) -> list[str]:
    """
    Argumentos (sin el binario) que generan el clip en loop. `video_args`: codec, calidad y preset del
    encoder elegido (los arma audio_to_video, igual que para la imagen fija).
    """
    inputs: list[str] = []
    for image in images:
        inputs += ["-i", str(image)]
    return [
        "-y",
        *inputs,
        "-filter_complex",
        build_filter(len(images), resolution, fps, slide_seconds, transition_seconds, motion, fit),
        "-map", "[out]",
        *video_args,
        "-r", str(fps),
        "-g", str(fps * _GOP_SECONDS),
        "-an",
        str(output),
    ]


def build_mux_args(loop: Path, audio: Path, output: Path, copy_audio: bool) -> list[str]:
    """Un video: el clip repetido hasta cubrir el audio, sin recodificar el video."""
    audio_args = ["-c:a", "copy"] if copy_audio else ["-c:a", "aac", "-b:a", "192k"]
    return [
        "-y",
        "-stream_loop", "-1",
        "-i", str(loop),
        "-i", str(audio),
        "-map", "0:v",
        "-map", "1:a",
        "-c:v", "copy",
        *audio_args,
        "-shortest",
        str(output),
    ]
