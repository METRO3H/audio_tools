---
name: repo-improve
description: Audita el repo por dimensiones y aplica, sin pedir confirmación, solo las mejoras que superan una rúbrica de decisión y todas las puertas de verificación. Trabaja en refactor/v5, es pausable y reanudable, y termina con un informe. Usar con /repo-improve [dimensión|next]; sin argumento equivale a next.
---

# repo-improve — mejora sistemática y autónoma del repo

Argumento: una dimensión (`D1`…`D6`) o `next`. **Sin argumento equivale a `next`**: la primera dimensión
sin terminar según el estado, recorriéndolas en este orden (no en el orden numérico):

**D3 → D2 → D6 → D1 → D5 → D4**

Primero los tests (red de seguridad), después los defectos reales, después los refactores grandes
(ya con red), y la documentación al final, para que describa el código definitivo y no haya que
rehacerla. Responder y escribir el informe en **español**; commits en **inglés**.

La autonomía de este skill es **explícita y acotada**: reemplaza la regla de "no commitear sin
pedirlo" solo para commits en `refactor/v5`. Nunca `push`, `merge`, `rebase` ni `reset`.

## 0. Antes de tocar nada (si algo falla, parar y escribir el motivo en el estado)

1. Leer `CLAUDE.md` completo.
2. `git branch --show-current` debe ser `refactor/v5`. `git status --short` debe estar limpio salvo
   `.claude/improve/` (el estado, que no se commitea). Si hay otros cambios, no son necesariamente un
   error: pueden ser una mejora cortada a mitad (ver el punto 5).
3. Correr la batería. Debe dar la línea base de `CLAUDE.md`. Si no, parar: no mejorar sobre una base rota.
   Si hay una mejora cortada a mitad (punto 5), correr la batería después de resolverla.
4. Leer el uso con `mcp__ccd_session_mgmt__get_usage` (cargarlo con ToolSearch si hace falta). Si el
   límite **semanal** ya está en **70%** o más, no empezar: escribir el estado y avisar cuándo se reinicia.
   El nivel de la ventana de 5 horas no impide empezar.
5. Si existe `.claude/improve/STATE.md`, **reanudar** desde ahí; si no, crearlo. Al reanudar, buscar en el
   estado la fila marcada `en curso`:
   - Si el árbol tiene cambios sin commitear, son de esa mejora. Mirar `git diff`: si el cambio está
     completo y la batería y la mutación pasan, terminarlo y commitearlo; si está a medias o no se puede
     verificar, revertirlo con `git restore <rutas>` (borrando a mano los archivos nuevos que haya creado)
     y marcar la fila `fallido: cortado a mitad`. Escribir qué se decidió.
   - Si el árbol está limpio, la fila `en curso` no llegó a editar nada: volver a `pendiente`.

## 1. Presupuesto y parada

- Máximo **8 mejoras aplicadas** por corrida y **2 agentes en paralelo** como mucho. Ese tope es de
  tamaño de la corrida: una sesión larga acumula contexto y cada turno cuesta más.
- **No hay parada por la ventana de 5 horas.** Si el límite se agota, la sesión espera al reinicio y se
  continúa; lo que importa es que el estado esté al día para poder retomar (ver sección 6).
- Releer el uso antes de cada mejora. Si el límite **semanal** llega al **70%**: terminar la mejora en
  curso (o revertirla si no llegó a verificarse), actualizar el estado, escribir el informe y parar,
  porque agotarlo bloquea días y no horas.
- Modelos: sesión principal en Opus 5.5 con esfuerzo `medium` (decide y aplica). Auditores como
  subagentes `Explore` con `model: "sonnet"`; inventarios triviales con `model: "haiku"`.

## 2. Dimensiones (una por tanda)

| Id | Qué buscar | Pistas del repo |
|---|---|---|
| D1 | Duplicación y archivos grandes con responsabilidades mezcladas | `api.py`, `core/models.py`, `model_manager.py`, `TranslateFilenamesView.svelte`, `TranslateSrtView.svelte` |
| D2 | Bugs y casos límite en `core/` (cancelación, rutas, hilos, errores tragados) | runners, `jobs.py`, `core/network/` |
| D3 | Huecos de tests y aserciones débiles (mutaciones que sobreviven) | vistas sin test propio, `core/actions/` |
| D4 | Documentación y comentarios desactualizados o contradictorios | docstring de `api.py`, `README.md` |
| D5 | Consistencia del frontend: patrones a mano donde existe un primitivo compartido, a11y | `useToolRun`, `persisted`, `Modal` |
| D6 | Seguridad y robustez: `subprocess`, rutas, temporales, entradas del usuario | `api.py`, `core/ffmpeg*`, `util/` |

## 3. Auditar

Cada auditor devuelve hallazgos con **evidencia**: `archivo:línea`, qué pasa y cómo comprobarlo. Sin
evidencia no es un hallazgo. **La sesión principal verifica cada hallazgo** (lee el código real o lo
reproduce con un test) antes de puntuarlo: se descartan falsos positivos y se anotan como `descartado`.

## 4. Rúbrica de decisión

Puntuar de 1 a 5: **impacto**, **riesgo** (5 = más riesgo), **confianza**; y **esfuerzo** S/M/L.

Se aplica **solo si**: confianza ≥ 4, riesgo ≤ 2, impacto ≥ 3, esfuerzo ≤ M y **no** está en la lista
de vedados. Todo lo demás va al informe como `requiere decisión`.

Si hay más de una forma de arreglarlo, escribir las dos y elegir por este orden: (1) no cambia
contratos, (2) menos archivos tocados, (3) más fácil de revertir, (4) más cobertura de tests. Anotar
la opción descartada y por qué.

**Vedados (nunca se aplican solos):**
- Cambios visibles en la UI que requieren verlos en la app (foco, capa superior, estilos, scroll).
- Nombres o payloads de eventos `audiotools:*` y firmas públicas de `api.py`.
- Claves de `localStorage`, esquema de `stats_db.py` y cualquier dato de usuario persistido.
- Dependencias, valores por defecto de `config.py`, borrar archivos, tocar `models/` o `ffmpeg/`.
- Cualquier cosa que no se pueda cubrir con un test automático.

## 5. Aplicar (una mejora a la vez)

0. Marcar la fila del hallazgo como `en curso` en el estado **antes de editar**, con las rutas que
   piensa tocar. Así un corte a mitad se puede reconstruir al reanudar (sección 0, punto 5).
1. Tests de caracterización antes de mover código (refactors).
2. Cambio mínimo; releer cada archivo antes de editarlo.
3. Batería completa. 4. Una mutación con `Edit` sobre la lógica nueva (ver `CLAUDE.md`).
5. Si **cualquier** puerta falla, o la mutación sobrevive y no se puede cubrir: revertir solo ese
   cambio con `git restore <rutas>` (y borrar a mano los archivos nuevos que haya creado), marcarlo
   `fallido` en el estado con el motivo, y seguir con el siguiente. No insistir más de una vez.
6. Si todo pasa: `git add <rutas>` explícitas y **un commit por mejora**
   (`<tipo>(<scope>): …` en inglés, cuerpo breve con el porqué, y la línea `Co-Authored-By` que
   indique el entorno). Registrar el hash en el estado.

## 6. Estado: `.claude/improve/STATE.md` (no se commitea ni se agrega con `git add`)

Tabla con una fila por hallazgo: `id | dimensión | archivo:línea | evidencia | impacto/riesgo/confianza/esfuerzo | decisión | estado | commit`.
Estados de una fila: `pendiente`, `en curso` (con las rutas a tocar), `aplicado`, `fallido`,
`descartado`, `requiere decisión`.
Más: dimensión en curso, mejoras aplicadas en esta corrida y último uso leído. Actualizarlo después de
cada hallazgo y de cada mejora, y marcar `en curso` antes de editar, para que cortar la sesión en
cualquier punto no pierda nada.

## 7. Informe: `.claude/improve/REPORT.md`

1. **Aplicado**: commit, qué cambió, qué se ganó (líneas, duplicación, tests nuevos, riesgo evitado).
2. **Descartado**: falsos positivos y opciones no elegidas, con el motivo.
3. **Requiere decisión**: hallazgos fuera de la rúbrica, con la recomendación y el costo de cada opción.
4. **A probar a mano en la app**: todo lo visible que no cubre jsdom.
5. **Fallidos** y por qué. 6. Uso consumido (ventana de 5 horas y semanal) y qué dimensión sigue.

Cerrar el turno con un resumen de 5 líneas y la ruta del informe. No presentar el informe como si
lo no verificado lo estuviera.
