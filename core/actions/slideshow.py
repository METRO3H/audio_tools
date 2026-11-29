"""
core/actions/slideshow.py
-------------------------
El fondo "slideshow" de Audio→Video: las imágenes se suceden con un fundido suave y, mientras se ve
cada una, un movimiento lento (efecto Ken Burns) que alterna acercar, desplazar a la derecha, alejar
y desplazar a la izquierda.

Para que no tarde una eternidad con audios de una hora, el slideshow NO se codifica a lo largo de
todo el audio: se genera UNA vez un clip corto que recorre todas las imágenes y vuelve a la primera
sin corte visible (un loop), y después cada video repite ese clip hasta cubrir su audio, sin
recodificar (`-stream_loop -1 ... -c:v copy`). El clip es el mismo para todos los audios.

Cómo queda el loop sin salto: se arma la secuencia S1 … SN S1 (la primera imagen otra vez al final)
con fundidos entre cada par, y se recorta desde T (la duración del fundido) hasta N·(D−T)+T. El
primer y el último cuadro son el mismo: S1 en su segundo T.

Con UNA sola imagen no hay fundidos: fundirla en sí misma volvía el zoom a cero de golpe en cada
vuelta del loop. Con movimiento, la imagen se acerca y se aleja con un movimiento suave (coseno)
durante 2·D, y el último cuadro empalma con el primero; sin movimiento, queda fija durante D.

Por qué `perspective` y no `zoompan`: zoompan recorta en posiciones y tamaños ENTEROS (y, en YUV
4:2:0, de a 2 píxeles), así que un movimiento lento avanza a escalones (varios cuadros quietos y
un salto), que se ve como una cámara que tiembla. `perspective` interpola con precisión de subpíxel:
cada cuadro avanza la fracción de píxel que le toca.

    loop_duration(n, D, T) = n·(D − T)   (una imagen: 2·D con movimiento, D sin)
    build_loop_args(...)   los argumentos de ffmpeg que generan el clip
    build_mux_args(...)    los de cada video: clip en loop + audio
"""

from __future__ import annotations

from pathlib import Path

FIT_MODES = ("blur", "crop")

# Zoom máximo (1.0 → 1.0 + ZOOM): sutil a propósito. Con 1920 px de ancho, el desplazamiento
# lateral recorre ~175 px a lo largo de la imagen.
ZOOM = 0.10
# Un keyframe cada 10 s. Lo que ocupa el video depende casi solo de esto y de la calidad: con un
# keyframe por segundo el clip ocupaba ~70 % más. Cortar el clip copiado al largo del audio no
# necesita keyframes (solo empezar), así que espaciarlos no alarga los videos.
_GOP_SECONDS = 10
# Fondo difuminado: se calcula a la mitad de tamaño (es borroso igual) y se estira; es mucho más
# barato que difuminar a tamaño completo y se ve igual.
_BLUR_SIGMA_AT_HALF = 10


def loop_duration(count: int, slide_seconds: float, transition_seconds: float, motion: bool = True) -> float:
    if count == 1:
        return 2 * slide_seconds if motion else slide_seconds
    return count * (slide_seconds - transition_seconds)


def _size(resolution: str) -> tuple[int, int]:
    w, h = resolution.lower().split("x")
    return int(w), int(h)


def _window(index: int, frames: int) -> tuple[str, str, str]:
    """
    (zoom, x, y) de la ventana visible para la imagen `index`, como expresiones de `perspective`
    (W, H = tamaño del cuadro; `in` = número de cuadro). La ventana mide W/zoom × H/zoom y su
    esquina superior izquierda está en (x, y). Todo es lineal en el tiempo: velocidad constante.
    """
    p = f"(in/{max(frames - 1, 1)})"
    pattern = index % 4
    if pattern == 0:      # acercar, centrado
        z = f"(1+{ZOOM}*{p})"
        x = f"((W-W/{z})/2)"
    elif pattern == 1:    # desplazar hacia la derecha
        z = f"{1 + ZOOM:g}"
        x = f"((W-W/{z})*{p})"
    elif pattern == 2:    # alejar, centrado
        z = f"(1+{ZOOM}*(1-{p}))"
        x = f"((W-W/{z})/2)"
    else:                 # desplazar hacia la izquierda
        z = f"{1 + ZOOM:g}"
        x = f"((W-W/{z})*(1-{p}))"
    y = f"((H-H/{z})/2)"
    return z, x, y


def _breathing_window(frames: int) -> tuple[str, str, str]:
    """
    (zoom, x, y) de una sola imagen: se acerca y vuelve a alejarse, centrada, a lo largo de `frames`
    cuadros. Con un coseno arranca y frena suave (sin cambio de dirección brusco); el cuadro
    `frames` (que no se genera) sería igual al 0, así que el loop empalma sin salto.
    """
    z = f"(1+{ZOOM}*(1-cos(2*PI*in/{frames}))/2)"
    return z, f"((W-W/{z})/2)", f"((H-H/{z})/2)"


def _motion_filter(index: int, frames: int, window=None) -> str:
    """`perspective` que lleva la ventana (`_window`, o la dada) a todo el cuadro, en cada cuadro."""
    z, x, y = window if window is not None else _window(index, frames)
    right, bottom = f"{x}+W/{z}", f"{y}+H/{z}"
    return (
        f"perspective=x0='{x}':y0='{y}':x1='{right}':y1='{y}':"
        f"x2='{x}':y2='{bottom}':x3='{right}':y3='{bottom}':interpolation=cubic:eval=frame"
    )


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
    frames = round(slide_seconds * fps)
    parts: list[str] = []

    for i in range(count):
        # 1) La imagen ocupando todo el cuadro: recortada, o entera sobre un fondo difuminado de sí misma.
        if fit == "crop":
            parts.append(
                f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h},setsar=1[f{i}]"
            )
        else:
            half_w, half_h = max(w // 2, 2), max(h // 2, 2)
            parts.append(
                f"[{i}:v]split[a{i}][b{i}];"
                f"[a{i}]scale={half_w}:{half_h}:force_original_aspect_ratio=increase,crop={half_w}:{half_h},"
                f"gblur=sigma={_BLUR_SIGMA_AT_HALF},scale={w}:{h}[bg{i}];"
                f"[b{i}]scale={w}:{h}:force_original_aspect_ratio=decrease[fg{i}];"
                f"[bg{i}][fg{i}]overlay=(W-w)/2:(H-h)/2,setsar=1[f{i}]"
            )
        # 2) La imagen repetida `frames` veces, con el movimiento. 4:4:4 mientras se interpola (el
        #    color no se mueve a saltos). xfade exige un frame rate constante y declarado: se fija
        #    después del recorte.
        if count == 1:
            # Una sola imagen: sin fundidos (ver el docstring del módulo).
            total = frames * 2 if motion else frames
            moving = f",{_motion_filter(0, total, _breathing_window(total))}" if motion else ""
            parts.append(
                f"[f0]format=yuv444p,loop=loop={total - 1}:size=1,setpts=N/{fps}/TB{moving},"
                f"trim=end_frame={total},setpts=PTS-STARTPTS,fps={fps},format=yuv420p[out]"
            )
            return ";".join(parts)
        moving = f",{_motion_filter(i, frames)}" if motion else ""
        parts.append(
            f"[f{i}]format=yuv444p,loop=loop={frames - 1}:size=1,setpts=N/{fps}/TB{moving},"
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
    Argumentos (sin el binario) que generan el clip en loop. `video_args`: codec, calidad y preset
    (los arma audio_to_video).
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
