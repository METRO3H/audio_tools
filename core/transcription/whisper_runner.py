import threading
from pathlib import Path
from typing import Callable
import gc

from core.jobs import describe_error

# Qué modelos, dispositivos e idiomas se ofrecen y con qué valores por defecto vive en
# core/transcription/options.py (sin importar faster_whisper).

# faster_whisper se importa recién al cargar el primer modelo: arrastra ctranslate2, transformers y
# torch (~12 s), y como api.py importa este módulo, importarlo arriba demoraba la apertura de la app.
# Los tests reemplazan este atributo con monkeypatch para simular el modelo.
WhisperModel = None


def _whisper_model_class():
    global WhisperModel
    if WhisperModel is None:
        from faster_whisper import WhisperModel as model_class
        WhisperModel = model_class
    return WhisperModel


class WhisperRunner:
    """
    Runner para faster-whisper.
    Carga el modelo una sola vez y lo reutiliza mientras la configuración
    (model_size, device, compute_type) no cambie.
    """

    def __init__(self):
        self._model = None
        self._model_key: tuple | None = None
        self._cancelled = False
        self._lock = threading.Lock() 

    # ── API pública ───────────────────────────────────────────────────

    def run_sequential(
        self,
        configs: list,
        on_log: Callable[[str], None],
        on_done: Callable[[bool, list, str | None], None],
        on_progress: Callable[[float], None] | None = None,
        on_file_start: Callable[[int], None] | None = None,
        on_file_done: Callable[[int, list], None] | None = None,
    ) -> None:
        """
        `on_done(success, all_segments, error=None)`: `error` es el mensaje legible cuando el
        trabajo falla (None si terminó bien o se canceló).
        """
        self._cancelled = False
        thread = threading.Thread(
            target=self._sequential_worker,
            args=(configs, on_log, on_done, on_progress,
                  on_file_start, on_file_done),
            daemon=True,
        )
        thread.start()

    def cancel(self) -> None:
        self._cancelled = True

    @property
    def was_cancelled(self) -> bool:
        """True si se llamó a cancel() desde el último run_sequential."""
        return self._cancelled

    # ── Internals ─────────────────────────────────────────────────────

    def _get_model(self, model_size, device, compute_type):
        key = (model_size, device, compute_type)
        with self._lock:
            if self._model is None or self._model_key != key:
                self._model = _whisper_model_class()(
                    model_size, device=device, compute_type=compute_type,
                )
                self._model_key = key
            return self._model

    def _transcribe_file(
        self,
        model,
        config,
        on_log: Callable,
        on_progress: Callable | None,
    ) -> list | None:
        on_log(f"Transcribiendo {config.input_file.name}...")

        # Un código de idioma (ja, zh...); vacío o "auto" = que Whisper lo detecte.
        language = None if config.language in ("", "auto") else config.language

        segments_gen, info = model.transcribe(
            str(config.input_file),
            language=language,
            beam_size=config.beam_size,
            vad_filter=config.vad_filter,
            condition_on_previous_text=config.condition_on_previous_text,
            word_timestamps=config.word_timestamps,
            initial_prompt=config.initial_prompt or None,
        )

        detected = info.language
        prob     = info.language_probability
        on_log(f"Idioma detectado: '{detected}' (probabilidad {prob:.4f})")

        collected = []
        for segment in segments_gen:
            if self._cancelled:
                return None
            collected.append(segment)
            on_log(f"[{segment.start:.2f}s -> {segment.end:.2f}s] {segment.text.strip()}")
            if on_progress and config.total_duration > 0:
                on_progress(min(segment.end / config.total_duration, 1.0))

        if on_progress:
            on_progress(1.0)

        return collected

    def _sequential_worker(
        self,
        configs: list,
        on_log: Callable,
        on_done: Callable,
        on_progress: Callable | None,
        on_file_start: Callable | None,
        on_file_done: Callable | None,
    ):
        try:
            cfg0 = configs[0]
            on_log(f"Cargando modelo '{cfg0.model_size}' en {cfg0.device} ({cfg0.compute_type})...")
            model = self._get_model(cfg0.model_size, cfg0.device, cfg0.compute_type)

            all_segments: list[list] = []

            for i, cfg in enumerate(configs):
                if self._cancelled:
                    on_done(False, all_segments)
                    return

                if on_file_start:
                    on_file_start(i)

                segments = self._transcribe_file(model, cfg, on_log, on_progress)
                if segments is None:
                    on_done(False, all_segments)
                    return

                all_segments.append(segments)
                if on_file_done:
                    on_file_done(i, segments)

            on_done(True, all_segments)

        except Exception as e:
            on_log(f"[error] {e}")
            on_done(False, [], describe_error(e))

    def unload(self) -> None:
        with self._lock:
            if self._model is not None:
                del self._model
                self._model = None
                self._model_key = None
                gc.collect()
