from __future__ import annotations

import os
import time
import threading
from pathlib import Path
from typing import Callable

import config
from core.filenames import sanitize_name
from core.lang_detect import detect_language
from core.translation.base_runner import BaseTranslationRunner
from core.translation.model_manager import TranslationBackend
from core.translation import prompts

class FilenameTranslateRunner(BaseTranslationRunner):
    """
    Traduce nombres de archivo y de carpeta dentro de una carpeta, de forma
    recursiva.

    Flujo en dos pasos, separado a proposito para que el frontend pueda
    mostrar una vista previa (arbol con checkboxes) antes de tocar nada:

        1. scan(folder)              -> detecta idioma por archivo/carpeta,
                                          sin IA
        2. translate_preview(files)  -> traduce SOLO los que hacen falta
        3. apply_renames(pairs)      -> renombra en disco lo que el usuario
                                          dejo confirmado

    Independiente de la tool de .srt y de chapters: preset y work_info
    propios.
    """

    def __init__(self, backend: TranslationBackend | None = None) -> None:
        super().__init__(backend)

    # ── API publica ──────────────────────────────────────────────────────

    def scan(self, folder: Path) -> list[dict]:
        """
        Recorre `folder` recursivamente. Para cada archivo o carpeta,
        detecta el idioma de su nombre via lang_detect — sin usar el
        modelo. En archivos se ignora la extension para la deteccion (solo
        importa el stem); en carpetas se usa el nombre completo, ya que no
        hay concepto de extension. Marca needs_translation=False para lo
        que ya parece estar en ingles (o texto vacio/no detectable), asi
        el batch de traduccion no gasta tiempo en lo que no lo necesita.
        """
        results = []
        for p in sorted(folder.rglob("*")):
            is_dir = p.is_dir()
            name_for_lang = p.name if is_dir else p.stem
            lang = detect_language(name_for_lang)
            needs = lang is not None and lang != "en"
            results.append({
                "path": str(p),
                "relative_path": str(p.relative_to(folder)),
                "name": p.name,
                "is_dir": is_dir,
                "detected_lang": lang,
                "needs_translation": needs,
            })
        return results

    def translate_preview(
        self,
        files: list[dict],
        raw_publisher_info: str,
        base_prompt: str,
        glossary: str = "",
        model: str = "",
        n_gpu_layers: int | None = None,
        n_ctx: int | None = None,
        temperature: float | None = None,
        on_log: Callable[[str], None] | None = None,
        on_phase: Callable[[str], None] | None = None,
        on_work_info: Callable[[str], None] | None = None,
        on_work_info_stream: Callable[[str], None] | None = None,
        on_translate_stream: Callable[[str], None] | None = None,
    ) -> list[dict]:
        """
        Corre de forma SINCRONICA (el caller es responsable de invocarlo
        desde un hilo propio, tal como hace api.py). Devuelve la misma
        lista de entrada con "translated_name" agregado — igual al nombre
        original si needs_translation era False.
        """
        # Cada corrida arranca sin cancelar (como TranslateRunner/ChaptersTranslateRunner):
        # api.cancel() cancela todos los runners, también este, aunque el job cancelado sea otro.
        self._cancelled = False

        def log(msg):
            if on_log: on_log(msg)

        def phase(msg):
            if on_phase: on_phase(msg)

        n_gpu_layers = n_gpu_layers if n_gpu_layers is not None else config.TRANSLATION_N_GPU_LAYERS
        n_ctx        = n_ctx        if n_ctx        is not None else config.TRANSLATION_N_CTX
        temp         = temperature  if temperature  is not None else config.TRANSLATION_TEMPERATURE

        to_translate = [f for f in files if f["needs_translation"]]
        if not to_translate:
            log("Ningun archivo/carpeta necesita traduccion segun el detector de idioma.")
            return [{**f, "translated_name": f["name"]} for f in files]

        phase("Cargando modelo...")
        log(f"Cargando modelo {model}...")
        self._manager.load(model, n_gpu_layers, n_ctx)
        if self._cancelled:
            return [{**f, "translated_name": f["name"]} for f in files]

        work_info = ""
        if raw_publisher_info.strip():
            phase("Generando work info...")
            log("Generando work info del publisher (filenames)...")
            self._manager.set_progress({"label": "work info"})
            work_info = self._manager.generate_text(
                prompts.get_shared_prompt("work_info_extraction"),
                raw_publisher_info.strip(),
                temperature=temp,
                on_stream=(lambda tokens, text: on_work_info_stream(text)) if on_work_info_stream else None,
            )
            log(f"Work info generado:\n{work_info}")
            if on_work_info: on_work_info(work_info)

        if self._cancelled:
            return [{**f, "translated_name": f["name"]} for f in files]

        phase(f"Traduciendo {len(to_translate)} nombres...")
        log(f"Traduciendo {len(to_translate)} nombres de archivo/carpeta...")
        system_prompt = prompts.build_short_text_prompt(
            base_prompt, glossary, work_info,
        )
        # Para carpetas se traduce el nombre completo (no hay extension que
        # separar); para archivos, solo el stem.
        names_to_translate = [
            f["name"] if f["is_dir"] else Path(f["name"]).stem
            for f in to_translate
        ]
        self._manager.set_progress({"label": f"{len(names_to_translate)} nombres de archivo"})
        translated_names = self._manager.translate_texts(
            names_to_translate, system_prompt, temperature=temp,
            on_stream=(lambda tokens, text: on_translate_stream(text)) if on_translate_stream else None,
            on_retry_log=log,
        )

        translated_by_path = {}
        for f, new_name in zip(to_translate, translated_names):
            safe_name = self._sanitize(new_name)
            if f["is_dir"]:
                translated_by_path[f["path"]] = safe_name
            else:
                ext = Path(f["name"]).suffix
                translated_by_path[f["path"]] = f"{safe_name}{ext}"
            log(f"  {f['name']} -> {translated_by_path[f['path']]}")

        return [
            {**f, "translated_name": translated_by_path.get(f["path"], f["name"])}
            for f in files
        ]

    def apply_renames(self, renames: list[tuple[str, str]]) -> dict:
        """
        renames: [(old_path, new_name), ...] — solo los que el usuario dejo
        confirmados (checkbox tildado) en la vista previa.

        Se procesan del path mas profundo al menos profundo: si una carpeta
        y algo dentro de ella (archivo o subcarpeta) estan ambos en la
        lista, hay que renombrar los hijos antes que el padre — si se
        renombrara la carpeta primero, el old_path guardado para sus hijos
        quedaria apuntando a una ruta que ya no existe y el rename fallaria.

        Resuelve colisiones agregando " (2)", " (3)", etc. antes de escribir.
        Devuelve { renamed: [{old, new}], errors: [{path, error}] }.
        """
        ordered = sorted(renames, key=lambda r: len(Path(r[0]).parts), reverse=True)
        renamed, errors = [], []
        for old_path_str, typed_name in ordered:
            old_path = Path(old_path_str)
            # El nombre puede venir editado a mano en la vista previa: se limpia igual que los
            # traducidos, así ningún separador ("..\x", "C:\...", "a/b") lo saca de su carpeta.
            new_name = sanitize_name(str(typed_name))
            if new_name in ("", ".", "..") or Path(new_name).name != new_name:
                errors.append({"path": str(old_path), "error": f"Nombre no válido: «{typed_name}»."})
                continue
            if new_name == old_path.name:
                # Mismo nombre (el modelo no lo tradujo o el usuario no lo editó): no hay nada que
                # hacer. Sin esto, _unique_path encuentra al propio archivo y lo pasa a "x (2)".
                continue
            try:
                target = old_path.parent / new_name
                # Cambio solo de mayúsculas: en Windows el destino "existe" porque es el mismo
                # archivo. No es una colisión: se renombra directo en vez de pasar a "x (2)".
                if target.exists() and os.path.samefile(target, old_path):
                    new_path = target
                else:
                    new_path = self._unique_path(target)
                self._rename_with_retry(old_path, new_path)
                renamed.append({"old": str(old_path), "new": str(new_path)})
            except Exception as exc:
                # `new_name` viaja con el error: con él el frontend puede reintentar solo los fallidos
                # (la ruta vieja sigue valiendo, porque lo de adentro ya se renombró antes).
                errors.append({
                    "path": str(old_path),
                    "new_name": new_name,
                    "error": self._describe_rename_error(exc, old_path),
                    "in_use": self._in_use(exc),
                })
        return {"renamed": renamed, "errors": errors}

    # ── Renombrar con reintento ──────────────────────────────────────────

    # Un bloqueo momentáneo (el indexador de Windows, el antivirus, las miniaturas del Explorador)
    # suele soltarse en menos de un segundo: se reintenta antes de dar el renombre por fallido.
    RENAME_ATTEMPTS = 3
    RENAME_RETRY_DELAY = 0.5
    _sleep = staticmethod(time.sleep)

    @staticmethod
    def _in_use(exc: BaseException) -> bool:
        """¿Windows rechazó el renombre porque algo tiene abierto el archivo o la carpeta?"""
        # 5 = acceso denegado (carpeta abierta en el Explorador o con algo abierto adentro),
        # 32 = el archivo lo está usando otro proceso.
        return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32)

    def _rename_with_retry(self, old_path: Path, new_path: Path) -> None:
        for attempt in range(1, self.RENAME_ATTEMPTS + 1):
            try:
                old_path.rename(new_path)
                return
            except OSError as exc:
                if attempt == self.RENAME_ATTEMPTS or not self._in_use(exc):
                    raise
                self._sleep(self.RENAME_RETRY_DELAY)

    @classmethod
    def _describe_rename_error(cls, exc: BaseException, path: Path) -> str:
        if cls._in_use(exc):
            if path.is_dir():
                return (
                    f"Windows no dejó renombrar la carpeta «{path.name}»: está en uso. ¿Está abierta en el "
                    "Explorador, o hay un archivo de adentro abierto en otro programa? Ciérrala y pulsa "
                    "«Reintentar fallidos»."
                )
            return (
                f"Windows no dejó renombrar «{path.name}»: otro programa lo tiene abierto. Ciérralo y pulsa "
                "«Reintentar fallidos»."
            )
        if isinstance(exc, FileNotFoundError):
            return f"Ya no existe «{path.name}» (¿se movió o se renombró por fuera?)."
        return str(exc)

    # ── Helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _sanitize(name: str) -> str:
        return sanitize_name(name) or "untitled"

    @staticmethod
    def _unique_path(path: Path) -> Path:
        if not path.exists():
            return path
        stem, suffix, parent = path.stem, path.suffix, path.parent
        i = 2
        while True:
            candidate = parent / f"{stem} ({i}){suffix}"
            if not candidate.exists():
                return candidate
            i += 1
