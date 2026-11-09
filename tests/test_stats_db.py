"""Tests de core/translation/stats_db.py (persistencia sqlite de corridas)."""

import sqlite3
from contextlib import closing

import config
from core.translation import stats_db
from core.translation.stats import FileStats, RunStats

_REAL_DB = config.ROOT_DIR / "stats" / "translation_stats.db"


def _run_stats() -> RunStats:
    return RunStats(
        started_at="2026-01-01T00:00:00Z",
        finished_at="2026-01-01T00:10:00Z",
        model="modelo.gguf",
        n_gpu_layers=33,
        n_ctx=4096,
        temperature=0.25,
        source_language="japanese",
        output_subfolder="es",
        total_files=2,
        cancelled=True,
        succeeded_files=1,
        total_lines=120,
        total_blocks=8,
        model_load_seconds=3.5,
        translation_seconds=90.0,
        total_tokens_generated=5000,
        total_model_calls=11,
        lines_needed_retry=4,
        lines_never_translated=2,
        blocks_full_retried=1,
        gpu_vendor="nvidia",
        gpu_name="RTX",
        vram_used_mb=6000.0,
        vram_total_mb=8000.0,
        vram_measurement_method="nvml",
        files=[
            FileStats("a.srt", True, 70, 5, 50.0, 3000, 6, 3, 1, 1),
            FileStats("b.srt", False, 50, 3, 40.0, 2000, 5, 1, 1, 0),
        ],
    )


def _rows(query: str, params=()):
    with closing(sqlite3.connect(config.TRANSLATION_STATS_DB)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(query, params)]


def test_la_suite_no_usa_la_bd_real():
    # El fixture autouse de conftest.py redirige la ruta a un directorio temporal.
    assert config.TRANSLATION_STATS_DB.resolve() != _REAL_DB.resolve()


def test_save_run_guarda_cada_columna_de_runs():
    run_id = stats_db.save_run(_run_stats())
    # La BD es de sesion (ver conftest.py): se filtra por id, no se cuentan filas.
    [row] = _rows("SELECT * FROM runs WHERE id = ?", (run_id,))
    assert row.pop("id") == run_id
    assert row == {
        "started_at": "2026-01-01T00:00:00Z",
        "finished_at": "2026-01-01T00:10:00Z",
        "model": "modelo.gguf",
        "n_gpu_layers": 33,
        "n_ctx": 4096,
        "temperature": 0.25,
        "source_language": "japanese",
        "output_subfolder": "es",
        "cancelled": 1,
        "total_files": 2,
        "succeeded_files": 1,
        "total_lines": 120,
        "total_blocks": 8,
        "model_load_seconds": 3.5,
        "translation_seconds": 90.0,
        "total_tokens_generated": 5000,
        "total_model_calls": 11,
        "lines_needed_retry": 4,
        "lines_never_translated": 2,
        "blocks_full_retried": 1,
        "gpu_vendor": "nvidia",
        "gpu_name": "RTX",
        "vram_used_mb": 6000.0,
        "vram_total_mb": 8000.0,
        "vram_measurement_method": "nvml",
    }


def test_save_run_guarda_los_archivos_ligados_a_la_corrida():
    run_id = stats_db.save_run(_run_stats())
    rows = _rows("SELECT * FROM run_files WHERE run_id = ? ORDER BY id", (run_id,))
    for r in rows:
        r.pop("id")
    assert rows == [
        {"run_id": run_id, "file_name": "a.srt", "success": 1, "lines_total": 70, "blocks_total": 5,
         "elapsed_seconds": 50.0, "tokens_generated": 3000, "model_calls": 6,
         "lines_needed_retry": 3, "lines_never_translated": 1, "blocks_full_retried": 1},
        {"run_id": run_id, "file_name": "b.srt", "success": 0, "lines_total": 50, "blocks_total": 3,
         "elapsed_seconds": 40.0, "tokens_generated": 2000, "model_calls": 5,
         "lines_needed_retry": 1, "lines_never_translated": 1, "blocks_full_retried": 0},
    ]


def test_save_run_devuelve_ids_crecientes_y_tolera_corrida_sin_archivos():
    stats = _run_stats()
    stats.files = []
    first = stats_db.save_run(stats)
    second = stats_db.save_run(_run_stats())
    assert second > first
    assert len(_rows("SELECT * FROM runs WHERE id IN (?, ?)", (first, second))) == 2
    assert _rows("SELECT * FROM run_files WHERE run_id = ?", (first,)) == []
    assert len(_rows("SELECT * FROM run_files WHERE run_id = ?", (second,))) == 2
