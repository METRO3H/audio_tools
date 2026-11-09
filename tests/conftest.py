"""
tests/conftest.py
-----------------
Fixtures compartidas por toda la suite.

Aislamiento de la BD de estadisticas: cada corrida de run_translate_job
termina llamando a stats_db.save_run(), que escribe en
config.TRANSLATION_STATS_DB (stats/translation_stats.db, datos reales de
comparacion de modelos del usuario). Sin este fixture los tests agregaban
filas falsas a esa base en cada `pytest`.

Es de alcance de SESION a proposito: el runner emite `done` antes de su
`finally` que guarda las stats, asi que el hilo del job puede llegar a
save_run() despues de que el test termino. Un patch por test ya estaria
deshecho en ese momento y la fila caeria en la base real.
"""

import pytest

import config


@pytest.fixture(scope="session", autouse=True)
def _isolated_stats_db(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setattr(config, "TRANSLATION_STATS_DB", tmp_path_factory.mktemp("stats") / "translation_stats.db")
    yield
    mp.undo()
