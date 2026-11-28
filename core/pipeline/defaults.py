"""
core/pipeline/defaults.py
-------------------------
La plantilla de referencia (ASMR): con la convención de carpetas audios/noSe (voz) y audios/se
(con SFX); si no existen, ambas fuentes toman ./audios. El video usa de fondo un slideshow con
TODAS las imágenes de ./images (las originales: el video las reescala a su resolución).

    Audios voz   → ① Transcribe → ② Translate ─┐
    Audios final → ③ Audio→Video (slideshow) ──┴→ ④ Incrustar subtítulos (por key)
    Imágenes     → ③

Optimizar imagen sigue disponible como paso (y con la regla "todas las de images" optimiza todas),
pero el slideshow no lo necesita.
"""

from core.pipeline.model import SCHEMA_VERSION
from core.transcription import options as whisper_options
from core.video_encoding import SLIDESHOW_DEFAULTS


def asmr_template() -> dict:
    transcribe = {k: v for k, v in whisper_options.DEFAULTS.items()}
    transcribe.update({"initial_prompt": "", "output_subfolder": None})
    return {
        "schema_version": SCHEMA_VERSION,
        "id": "asmr",
        "name": "ASMR: transcribir, traducir y video con subtítulos",
        "sources": [
            {"id": "voz", "label": "Audios voz (sin SFX)", "kind": "audio", "rule": "voice"},
            {"id": "final", "label": "Audios final (con SFX)", "kind": "audio", "rule": "final"},
            {"id": "imagenes", "label": "Imágenes", "kind": "image", "rule": "all"},
        ],
        "steps": [
            {"id": "transcribir", "tool": "transcribe", "label": "", "target": "local", "on_existing": "skip",
             "inputs": {"audio": "source:voz"}, "params": transcribe, "ui": {}},
            {"id": "traducir", "tool": "translate", "label": "", "target": "local", "on_existing": "skip",
             "inputs": {"subtitle": "step:transcribir"},
             "params": {"source_language": "japanese", "output_subfolder": "english", "model": "",
                        "n_gpu_layers": 20, "n_ctx": 4096, "temperature": 0.3},
             "ui": {}},
            {"id": "video", "tool": "audio_to_video", "label": "", "target": "local", "on_existing": "skip",
             "inputs": {"audio": "source:final", "image": "source:imagenes"},
             "params": {"encoder": None, "crf": 23, "preset": None, "copy_audio": True,
                        "background_mode": "slideshow", "fps": SLIDESHOW_DEFAULTS["fps"],
                        "resolution": SLIDESHOW_DEFAULTS["resolution"],
                        "slide_seconds": SLIDESHOW_DEFAULTS["slide_seconds"],
                        "transition_seconds": SLIDESHOW_DEFAULTS["transition_seconds"],
                        "motion": SLIDESHOW_DEFAULTS["motion"], "fit": SLIDESHOW_DEFAULTS["fit"]},
             "ui": {}},
            {"id": "subtitulos", "tool": "embed_subtitles", "label": "", "target": "local", "on_existing": "skip",
             "inputs": {"video": "step:video", "subtitle": "step:traducir"},
             "params": {"language": "eng", "output_subfolder": "subtitled"}, "ui": {}},
        ],
    }
