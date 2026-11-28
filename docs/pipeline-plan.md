# Plan: tool Pipeline

Estado: **implementado (fases 1a–5), sin commitear, pendiente de prueba manual en la app**. Fecha: 2026-11-28.

## 0. Lo que se implementó y en qué se apartó del diseño

- **Tools nuevas (atómicas):** Optimizar imagen (`core/actions/optimize_image.py`) e Incrustar
  subtítulos (`core/actions/embed_subtitles.py`, salida `videos/subtitled/<stem>.mp4`, pista
  `mov_text`). Cada una con su vista y su tarjeta en Home.
- **Formularios compartidos:** `TranscribeOptionsFields` + `transcribeOptions.js`,
  `AudioToVideoOptionsFields` + `audioToVideoOptions.js`, `OptimizeImageFields`,
  `EmbedSubtitlesFields`, y `TranslationSettings` acepta un `store` externo.
- **Despachador de eventos** en `api.py` (`_dispatch` / `_add_event_observer`, privados).
- **Núcleo** en `core/pipeline/` (model, registry, sources, validate, runner, store, notify,
  defaults) y API `*_pipeline*` en `api.py`. UI en `frontend/src/features/pipeline/`.
- **Desvíos respecto del diseño:**
  - El orden de ejecución es el orden de la lista y cada entrada solo puede venir de una fuente o de
    un paso *anterior* (no hay ciclos posibles; mover un paso desconecta lo que queda después).
  - Eventos simplificados a dos: `audiotools:pipeline:run` (estado completo en cada cambio) y
    `audiotools:pipeline:alert`. El estado por archivo viaja dentro de `run`.
  - Merge y Diverge **no** están en el registro del pipeline v1 (no hacen falta para el flujo ASMR;
    agregarlos es un descriptor más en `registry.py`).
  - Un paso cuya salida solo alimenta entradas opcionales (la imagen de Audio→Video) y no recibe
    archivos se **omite** sin error (video con fondo negro). Si ese paso *falla*, el que depende de
    él se bloquea (no sale en silencio sin imagen).
  - Las plantillas guardan `params` (forma del backend) y `ui` (forma del formulario, opaca para el
    backend).
  - `api.cancel()` cancela el pipeline si hay uno corriendo (así "salir"/"cerrar" lo detienen).
- **Slideshow en Audio→Video** (`core/actions/slideshow.py`): fondo con varias imágenes, fundido y
  zoom/paneo sutil, encaje con fondo difuminado o recorte. Se genera una vez un clip corto en loop
  (sin corte visible) y cada video lo repite sin recodificar (`core/jobs.py::run_ffmpeg_prepared`).
  La plantilla ASMR usa ahora el slideshow con todas las imágenes originales de ./images (regla de
  fuente "all"); Optimizar imagen sale de la plantilla pero sigue disponible como paso.

Un pipeline encadena tools existentes, en orden y de forma secuencial, sobre **una carpeta
base**. Cada tool sigue siendo atómica; el pipeline solo las usa.

## 1. Decisiones tomadas

| # | Tema | Decisión |
|---|---|---|
| 1 | Editor | Lista de pasos (*stepper*) con conexiones por desplegable + mini-DAG de solo lectura. Sin lienzo de nodos en v1. |
| 2 | Subtítulos soft | Tool atómica nueva **Incrustar subtítulos** (video + srt → video, `-c copy`, pista `mov_text` en mp4 con idioma). No es una opción de Audio→Video. |
| 3 | Optimizar imagen | Tool atómica nueva **Optimizar imagen** (contrato de jobs, reutiliza `util/image_optimizer.py`). |
| 4 | Chapters / Filenames | Chapters, fuera de v1. Filenames: paso **Traducir nombres** (solo como primer paso): renombra en su lugar los archivos de las fuentes, una vez por nombre (se/noSe quedan emparejados), y los pasos siguientes usan las rutas nuevas. «Pedir confirmación» (apagado por defecto) detiene el pipeline con los nombres editables. Si falla, no corre nada más. Ver `core/pipeline/renames.py`. |
| 5 | Alcance | Una sola carpeta base por ejecución. Sin lote de varias obras. |
| 6 | Variantes SFX | Convención de carpetas: `audios/se` (con SFX) y `audios/noSe` (sin SFX). Si no existen, los audios están en `audios/`. |
| 7 | Fallos | Se frenan los pasos que dependen del que falló; los independientes siguen. **Notificación** inmediata cuando algo falla. |
| 8 | Salida ya existente | **Omitir** por defecto (con comprobación de que la salida está completa, ver §6.3). |
| 9 | Ejecución | Estrictamente secuencial. |
| — | Orquestación | En el backend (`core/pipeline/`), en un hilo; la UI es una vista del estado. |
| — | Modo remoto | Se elige por paso (p. ej. Transcribe remoto, Translate local). |

## 2. Principios (fronteras)

1. Las tools **no saben** que el pipeline existe: reciben su `*Options` y emiten
   `start/log/progress/done` como siempre.
2. El pipeline solo usa la API pública (`plan_X` / `run_X`) más un **registro de descriptores**
   que vive en `core/pipeline/registry.py` (metadatos: puertos, cardinalidad, mapeo de puertos a
   campos de `Options`, lectura de salidas desde el `plan`). La tool no lo importa.
3. El pipeline no crea tools ni produce archivos propios (salvo su estado en `pipelines/`). Si
   falta una capacidad, primero se crea como tool atómica útil por sí sola.

## 3. Hechos del código que condicionan el diseño

- `plan_X(options)` dice qué saldrá **y de qué entrada sale cada salida** (`files[].path →
  files[].output`), sin efectos. Es la base del linaje.
- `done` es todo o nada y no lista salidas: el resultado por archivo se obtiene comprobando en
  disco las salidas previstas por el `plan`.
- Un job a la vez: `cancel()` global, y los `run_*` ya liberan VRAM (Whisper ↔ LLM).
- Salidas en carpetas fijas (`base/videos`, `base/transcriptions/<sub>`); entradas libres.
- `from_dict` valida la forma; `resolve_*` valida existencia en disco → los archivos intermedios
  no se pueden planificar antes de que existan (validación en dos niveles, §5).
- FFmpeg cancelado deja la salida a medias (no se borra) → afecta a "omitir si existe" (§6.3).
- `_check_option_keys` rechaza claves desconocidas → las plantillas guardadas necesitan versión.
- Translate exige que todos los `.srt` sean de la misma obra (encaja con "una carpeta").

## 4. Modelo de datos

### 4.1 Artefactos
`audio`, `video`, `image`, `subtitle` (attrs `lang`, `format`). Cada artefacto:
`{ path, kind, attrs, key }`. `key` = identidad de la pista; en v1 es el **stem** del audio de
origen, y se hereda por el linaje del `plan`.

### 4.2 Nodos fuente
- **Audios voz**: `audios/noSe` si existe y tiene audios; si no, `audios`.
- **Audios final**: `audios/se` si existe y tiene audios; si no, `audios`.
- **Imagen**: `images/` (la más pequeña, sin `_opt`), o elegida a mano.
- Genérico: carpeta relativa + extensiones + selección manual que pisa a la regla.

Sin diferenciación, ambas fuentes de audio resuelven a los mismos archivos: el flujo funciona igual.
Nombres de carpeta sin distinguir mayúsculas (`noSe`, `nose`, `NOSE`).

### 4.3 Pasos y puertos (descriptores v1)

| Tool | Entradas | Salidas | Cardinalidad |
|---|---|---|---|
| Merge | audio[] o video[] | audio/video | N→1 |
| Diverge | audio/video | audio[]/video[] | 1→N |
| Optimizar imagen *(nueva)* | image | image | 1→1 |
| Audio→Video | audio[], image? (difundida) | video[] | N→N |
| Transcribe | audio[] | subtitle[] (`lang` = parámetro, `format` = parámetro) | N→N |
| Translate SRT | subtitle[] (`format=srt`) | subtitle[] (`lang=en`) | N→N |
| Incrustar subtítulos *(nueva)* | video[], subtitle[] (unidos por `key`) | video[] | N→N |

### 4.4 Conexiones
`lista → lista`, `uno → todos` (portada) y `unir por key` (srt·en ↔ video).

### 4.5 Parámetros de un paso
- **Fijos**: en la plantilla (modelo, temperatura, encoder…).
- **Al ejecutar**: se piden en cada ejecución (título, publisher info de Translate).
- **Derivados**: `base_folder` de la ejecución; prompt y glosario como **referencia al idioma**
  (se leen al ejecutar, no se copian).

### 4.6 Plantilla vs ejecución
- **Plantilla** (`pipelines/templates/<id>.json`): nodos, conexiones, parámetros, `schema_version`.
- **Ejecución** (`pipelines/runs/<id>.json`): plantilla congelada + carpeta base + archivos
  resueltos + estado por paso y por archivo + salidas producidas.
- `pipelines/` se agrega a `.gitignore`.

## 5. Validación

**Estática (antes de ejecutar):** tipos de puerto; cardinalidad; ciclos; entradas obligatorias;
`*Options.from_dict` con rutas previstas; restricciones cruzadas (p. ej. Transcribe en `txt`/`vtt`
hacia Translate); choques de salida entre pasos (misma carpeta/nombre); subcarpeta de Translate
igual a la de su entrada; emparejamiento incompleto por `key` (aviso: ese video sale sin subtítulos
o se excluye, según el paso); salidas que ya existen (se mostrarán como "se omitirá").

**Justo a tiempo (antes de cada paso):** el `plan_X` real, con los archivos ya en disco.

## 6. Ejecución

### 6.1 Orquestador
`core/pipeline/runner.py`, en un hilo. Por cada paso, en orden topológico (empates: orden del
usuario): arma opciones → filtra lo ya hecho → `plan_X` → `run_X` → espera el `done` de su
`job_id` → verifica salidas → registra → siguiente. Para esperar el `done`, `api.py` pasa sus
emisiones por un despachador con observadores (sin cambiar eventos ni tools).

### 6.2 Estados
Paso: `pendiente`, `bloqueado`, `corriendo`, `ok`, `ok con aviso`, `parcial`, `falló`,
`cancelado`, `omitido`. Por archivo: `pendiente`, `ok`, `omitido`, `falló`.
A los pasos siguientes solo pasan los archivos `ok` u `omitido`.

### 6.3 Omitir lo existente (sin caer en salidas a medias)
Se omite una salida si existe **y** parece completa:
- la ejecución actual o una anterior la registró como completada, o
- comprobación barata: video/audio con duración ≈ la de su entrada (ffprobe); `.srt` no vacío y
  parseable.
Si no pasa la comprobación, se rehace (y se dice en el log).

### 6.4 Fallos y notificación
- Política: frenar dependientes, seguir independientes.
- Al fallar un paso (o quedar `parcial`): aviso en la app (banner persistente con paso, archivo y
  error, y botón **Reintentar paso**) + parpadeo de la ventana en la barra de tareas si no tiene
  el foco (`FlashWindowEx` vía `ctypes`, sin dependencias) + sonido del sistema. La notificación
  nativa de Windows (toast) queda como mejora opcional (requiere dependencia).
- Reanudar: una ejecución fallida o cancelada se retoma desde el primer paso no terminado.

### 6.5 Cancelación y cierre
Cancelar = cancelar el paso en curso + detener la ejecución (estado guardado, reanudable).
Los avisos de salir/cerrar consideran también "pipeline corriendo" (entre pasos
`progress.running` es `false`).

### 6.6 Eventos nuevos
`audiotools:pipeline:run` (estado global), `audiotools:pipeline:step` (estado de un paso),
`audiotools:pipeline:item` (estado de un archivo en un paso), `audiotools:pipeline:alert`
(fallo a notificar). Todos con `run_id`. Listeners con nombre literal + test de sincronización.

### 6.7 API nueva (`api.py`)
`list_pipeline_tools()`, `list_pipeline_templates()`, `save_pipeline_template(t)`,
`delete_pipeline_template(id)`, `preview_pipeline(template, base_folder)` (fuentes resueltas,
emparejamiento y validación estática), `run_pipeline(template, base_folder, run_params, run_id)`,
`cancel_pipeline()`, `resume_pipeline(run_id)`, `get_pipeline_run(run_id)`.

## 7. UI

- Entrada nueva en Home: **Pipeline**.
- **Editor**: lista de pasos; cada entrada con desplegable de origen ("Fuente: Audios voz",
  "② Translate → srt·en"); mini-DAG; panel de validación con enlace al paso/puerto.
- **Opciones de cada paso**: el bloque de opciones de cada tool se extrae a un componente
  compartido (`TranscribeOptionsFields`, …) que usan la vista de la tool y el pipeline. Al agregar
  un paso se precargan los últimos ajustes de la tool (copia, no enlace).
- **Antes de ejecutar**: carpeta base, archivos resueltos por fuente, tabla de emparejamiento,
  qué se omitirá, parámetros "al ejecutar".
- **Ejecución**: pasos con estado, matriz archivo × paso, progreso del paso actual
  (`ProcessingView` + `progress`), logs, banner de fallo con Reintentar.

## 8. Fases

| Fase | Entrega | Verificación |
|---|---|---|
| 1a | Tool **Optimizar imagen** (backend + vista) | batería + mutación; UI manual |
| 1b | Tool **Incrustar subtítulos** (backend + vista) | batería + mutación; prueba manual con VLC/MPC |
| 1c | Extraer formularios de opciones de cada tool | caracterización antes; batería; UI manual |
| 1d | Despachador de eventos con observadores en `api.py` | batería (sin cambio de comportamiento) |
| 2 | `core/pipeline/`: modelo, registro, fuentes, linaje, validación | pytest puro |
| 3 | Orquestador, persistencia, omitir/verificar, API, eventos | pytest con tools falsas |
| 4 | Editor + vista previa + validación | vitest + a11y + UI manual |
| 5 | Vista de ejecución, matriz, notificación, reanudar | vitest + prueba real del ejemplo ASMR |
| v2 | Lote de carpetas, pasos con aprobación (Chapters/Filenames), lienzo, toast nativo | — |

Cada fase es un commit (o varios) independiente; ninguna rompe lo anterior.

## 9. Plantilla de referencia: ASMR

```
Fuente "Audios voz"  (audios/noSe | audios) ─audio[]─▶ ① Transcribe (ja, srt) ─▶ ② Translate (en) ─srt·en[]─┐
                                                                                                         │ por key
Fuente "Audios final" (audios/se | audios)  ─audio[]─▶ ④ Audio→Video ─video[]──────────────────────────────▶ ⑤ Incrustar subtítulos
Fuente "Imagen" (images/) ─▶ ③ Optimizar imagen ─image─▶ ④
```

`key` = stem del audio: requiere que el archivo en `se/` y en `noSe/` se llamen igual. Si un stem
no tiene pareja, la validación lo avisa antes de ejecutar.

## 10. Abierto (no bloquea la fase 1)

- Carpeta de salida de Incrustar subtítulos: propuesta `base/videos/subtitled/<stem>.mp4`
  (no sobrescribe el video de entrada; encaja con "omitir").
- Contenedor: mp4 + `mov_text` (los videos de Audio→Video ya son mp4). mkv solo si hiciera falta
  conservar estilos.
