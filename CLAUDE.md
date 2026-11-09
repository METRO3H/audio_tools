# Audio Tools — guía para Claude

App de escritorio para Windows (pywebview): backend Python + UI Svelte 5. Procesa audio/video con
FFmpeg, transcribe con faster-whisper y traduce subtítulos, capítulos y nombres de archivo con
LLMs locales (llama.cpp). Ver `README.md` para las funciones de cara al usuario.

## Verificación (la batería)

Línea base en `2ae1045` (si no da esto en un árbol limpio, algo está roto: parar y avisar):

| Comando | Resultado esperado |
|---|---|
| `python -m pytest -q` (desde la raíz) | 607 passed, 2 xfailed |
| `cd frontend && npx vitest run` | 493 passed, 33 archivos |
| `cd frontend && npx vitest run tests/a11y.test.js` | 37 passed |
| `cd frontend && npx vite build` | termina bien, **0 avisos** (`dist_ui/` está ignorado) |

Los números suben cuando se agregan tests; lo que no puede pasar es que baje alguno o falle uno.
Instalación: `pip install pytest requests websocket-client Pillow langid lingua-language-detector`
y `npm install` dentro de `frontend/`. Shell: Git Bash en Windows (rutas `/c/Projects/...`).

## Estructura

- `api.py` — clase expuesta a pywebview (`window.pywebview.api.*`). Cada método público lo llama el
  frontend. Los eventos vuelven con `window.evaluate_js` como `CustomEvent`.
- `core/jobs.py` — **contrato de jobs**: `JobEvents` (`start/log/progress/done`), `job_errors`,
  `job_id_from`. Una tool migrada recibe un `*Options` (validado en `core/models.py` con
  `from_dict`), corre en un hilo y reporta por eventos; los fallos llegan como
  `done{success:false, error}`, no como excepción. Cancelar no es error.
- `core/translation/` — `runner.py` (SRT), `chapters_runner.py`, `filenames_runner.py` heredan de
  `base_runner.py`; `model_manager.py` (llamadas al modelo, reintentos); `job.py` (adaptadores
  runner → eventos); `*_action.py`; `stats_db.py` (SQLite de estadísticas).
- `core/transcription/`, `core/actions/`, `core/network/` (mediador de la LAN), `util/`.
- `frontend/src/` — `app/`, `shared/` (`ui/` primitivos, `components/`, `state/` hooks,
  `services/bridge`), `features/<tool>/`. Alias de Vite: `@shared`, `@translate`, `@transcribe`,
  `@merge`, `@diverge`, `@audio-to-video`, `@home`, `@app`.
- Tests: `tests/` (pytest) y `frontend/tests/` (vitest + jsdom; `setup.js` simula `<dialog>`).

## Contratos que no se rompen sin avisar

- Eventos genéricos `audiotools:start|log|progress|file|done` (con `job_id`).
- Familia de traducción `audiotools:translation:*` (común: `phase`, `work_info`,
  `work_info_stream`, `preview_ready`; extensiones por tool). `tests/test_translation_event_sync.py`
  cruza lo que emite `core/translation/job.py` con los `addEventListener("…")` del frontend: los
  nombres deben ir como **literales** en `addEventListener`.
- Firmas de los métodos públicos de `api.py`, claves de `localStorage` (`persisted()`) y el esquema
  SQLite de `stats_db.py` (datos de usuario ya guardados).

## Convenciones

- Idioma: comentarios, docstrings, textos de UI y conversación en **español**; commits en **inglés**
  (Conventional Commits: `refactor(scope): …`, `fix(scope): …`, `feat: …`).
- Svelte 5 con runes; indentación de 3 espacios en `.svelte`. Reutilizar lo compartido antes de
  inventar: `Modal`, `ConfirmModal`, `useToolRun`, `useExecutionTarget`, `persisted`,
  `TranslationSettings`, `PromptEditorModal`, `FileInfoRow`.
- Git avisa "LF will be replaced by CRLF": es normal (autocrlf). Agregar archivos **por ruta**, nunca
  `git add -A`. Ignorados a propósito: `dist_ui/`, `models/`, `ffmpeg/`, `stats/`, `exports/`,
  `core/translation/prompts/`, `.claude/worktrees/`.
- Releer el archivo real antes de editarlo; no reconstruir de memoria.

## Estándar de verificación de cada cambio

1. Batería completa (tabla de arriba) sin regresiones.
2. Una **mutación** sobre la lógica nueva: romper a propósito una condición clave, confirmar que un
   test falla, restaurar y confirmar que el archivo quedó idéntico (`git diff` igual que antes). Si la
   mutación sobrevive, falta un test: agregarlo, no ignorarlo. Hacer la mutación con `Edit`; `sed`
   con escapes (`\n`, `+`) falla en silencio en este entorno, y hay que comprobar que se aplicó.
3. Para refactors: tests de caracterización **antes** de mover código.

## Lo que los tests no verifican

jsdom no valida foco real, capa superior de `<dialog>`, estilos ni scroll. Todo cambio visible de UI
queda como pendiente de prueba manual en la app, y se dice así en el informe.

## Preferencias de quien mantiene el repo

- En un tema nuevo: discutir el enfoque antes de escribir código; ante ambigüedad o efectos
  secundarios no considerados, preguntar.
- No commitear ni hacer `push`/`merge` sin que se pida. Excepción acotada: el skill `repo-improve`
  commitea en `refactor/v5`, sin `push` ni `merge`.
- Informar con fidelidad: si algo falla o no se verificó, decirlo.

## Deuda conocida (no es trabajo asignado)

- El docstring de `api.py` está desactualizado: dice que Chapters y Filenames "siguen con el
  protocolo anterior", pero ya usan el contrato de jobs.
- `audiotools:translation:phase` (en SRT) y `…:stats` no tienen listener en pantalla.
- La pestaña "Bloque" del modal de prompt de SRT incluye los reintentos del bloque; ningún test lo cubre.
- Un directorio vacío `.claude/worktrees/paso6-continuacion-813ba5` puede persistir en Windows.
