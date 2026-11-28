"""
core/pipeline/
--------------
Pipeline: encadena tools existentes, en orden y de forma secuencial, sobre UNA carpeta base.

    model.py     plantilla (fuentes + pasos) y su validación de forma
    registry.py  descriptor de cada tool: puertos, cómo armar sus opciones y leer su plan
    sources.py   qué archivos toma cada fuente de la carpeta base
    validate.py  validación estática y vista previa (con los archivos reales de las fuentes)
    runner.py    ejecución secuencial, verificación de salidas, omitir lo ya hecho, reanudar
    store.py     plantillas y ejecuciones guardadas (user_data/pipelines)
    notify.py    aviso cuando algo falla (parpadeo de la ventana + sonido)

Las tools no importan nada de aquí: el pipeline las usa por su API pública (plan_X / run_X) a
través de un `host` (ver runner.ToolHost), que en la app es api.AudioToolsAPI.
"""
