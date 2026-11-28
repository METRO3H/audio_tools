"""
Preferencias de la interfaz (core/ui_state.py): lo que permite que las opciones de cada tool
sobrevivan al cerrar la app.
"""
import json
import threading

import pytest

from core.ui_state import MAX_VALUE_BYTES, UiStateStore


@pytest.fixture
def path(tmp_path):
    return tmp_path / "user_data" / "ui_state.json"


def test_sin_archivo_no_hay_preferencias(path):
    assert UiStateStore(path).load() == {}


def test_lo_guardado_lo_lee_otra_instancia_como_al_reabrir_la_app(path):
    UiStateStore(path).save("transcribe_config", {"modelSize": "small", "vadFilter": False})
    UiStateStore(path).save("merge_config", {"outputFormat": "m4a"})

    assert UiStateStore(path).load() == {
        "transcribe_config": {"modelSize": "small", "vadFilter": False},
        "merge_config": {"outputFormat": "m4a"},
    }


def test_guardar_una_clave_no_toca_las_demas(path):
    store = UiStateStore(path)
    store.save("merge_config", {"outputFormat": "mp3"})
    store.save("diverge_config", {"intervalMins": 20})
    store.save("merge_config", {"outputFormat": "flac"})
    assert store.load() == {"merge_config": {"outputFormat": "flac"}, "diverge_config": {"intervalMins": 20}}


@pytest.mark.parametrize("contenido", ["{roto", "[1, 2]", '"texto"', ""])
def test_un_archivo_corrupto_se_trata_como_vacio_y_se_puede_volver_a_guardar(path, contenido):
    path.parent.mkdir(parents=True)
    path.write_text(contenido, encoding="utf-8")
    store = UiStateStore(path)
    assert store.load() == {}
    store.save("merge_config", {"outputFormat": "mp3"})
    assert store.load() == {"merge_config": {"outputFormat": "mp3"}}


def test_entradas_invalidas_dentro_del_archivo_se_ignoran_una_por_una(path):
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"merge_config": {"outputFormat": "mp3"}, "Mala Clave": {}, "diverge_config": 5}), encoding="utf-8")
    assert UiStateStore(path).load() == {"merge_config": {"outputFormat": "mp3"}}


@pytest.mark.parametrize("key", ["", "Con Espacios", "../fuera", "x" * 65, 3, None])
def test_clave_invalida(path, key):
    with pytest.raises(ValueError):
        UiStateStore(path).save(key, {})


@pytest.mark.parametrize("value", [[1, 2], "texto", None, 5])
def test_el_valor_tiene_que_ser_un_objeto(path, value):
    with pytest.raises(ValueError):
        UiStateStore(path).save("merge_config", value)


def test_un_valor_demasiado_grande_se_rechaza_sin_tocar_el_archivo(path):
    store = UiStateStore(path)
    store.save("merge_config", {"outputFormat": "mp3"})
    with pytest.raises(ValueError):
        store.save("merge_config", {"x": "a" * MAX_VALUE_BYTES})
    assert store.load() == {"merge_config": {"outputFormat": "mp3"}}


def test_un_guardado_viejo_que_llega_tarde_no_pisa_uno_nuevo(path):
    store = UiStateStore(path)
    assert store.save("srt", {"v": "nuevo"}, seq=5) is True
    assert store.save("srt", {"v": "viejo"}, seq=4) is False
    assert store.save("srt", {"v": "repetido"}, seq=5) is False
    assert store.load()["srt"] == {"v": "nuevo"}
    # La secuencia es por clave: otra clave arranca de cero.
    assert store.save("otra", {"v": 1}, seq=1) is True


@pytest.mark.parametrize("seq", ["3", 1.5, True])
def test_seq_tiene_que_ser_entero(path, seq):
    with pytest.raises(ValueError):
        UiStateStore(path).save("merge_config", {}, seq=seq)


def test_guardados_concurrentes_de_claves_distintas_no_se_pierden(path):
    store = UiStateStore(path)
    threads = [threading.Thread(target=store.save, args=(f"tool_{i}", {"i": i})) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert store.load() == {f"tool_{i}": {"i": i} for i in range(20)}


def test_la_escritura_no_deja_el_temporal(path):
    UiStateStore(path).save("merge_config", {"outputFormat": "mp3"})
    assert sorted(p.name for p in path.parent.iterdir()) == ["ui_state.json"]
