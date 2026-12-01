"""Testes do progresso durável do pipeline de mercado (F4).

Prova: (a) a tabela existe após init; (b) create→update→finish transita
running→done; (c) get_pipeline_progress devolve o run ao vivo e some após
2h (stale); (d) run_id=None silencia o progresso sem quebrar; (e) falha de
escrita de progresso não derruba a análise.

Executar: pytest tests/test_market_progress.py -v
"""

import sys
from pathlib import Path

import pytest

BACKEND_PATH = Path(__file__).parent.parent / "backend"
sys.path.insert(0, str(BACKEND_PATH))

import market_db


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from main import app

    return TestClient(app)


@pytest.fixture
def mkt_db(tmp_path, monkeypatch):
    db = tmp_path / "market_progress.db"
    market_db.init_market_db(db)
    monkeypatch.setattr("market_db.DB_FILE", db)
    return db


def _has_table(db: Path) -> bool:
    import sqlite3

    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='market_pipeline_runs'"
        ).fetchall()
        return len(rows) == 1
    finally:
        conn.close()


class TestProgressLifecycle:
    def test_tabela_criada_no_init(self, mkt_db):
        assert _has_table(mkt_db)

    def test_create_update_finish_transita_running_para_done(self, mkt_db):
        market_db.create_pipeline_run(mkt_db, "r1", "Dev")
        market_db.update_pipeline_run(mkt_db, "r1", "analise", "IA 5/20", jobs_analyzed=5)
        p = market_db.get_pipeline_progress(mkt_db)
        assert p["status"] == "running"
        assert p["stage"] == "analise"
        assert p["jobs_analyzed"] == 5
        market_db.finish_pipeline_run(mkt_db, "r1", "done", jobs_analyzed=20)
        p2 = market_db.get_pipeline_progress(mkt_db)
        assert p2["status"] == "done"
        assert p2["jobs_analyzed"] == 20

    def test_sem_run_devolve_none(self, mkt_db):
        assert market_db.get_pipeline_progress(mkt_db) is None

    def test_run_antigo_estale_vira_none(self, mkt_db, monkeypatch):
        """Run finalizado há mais de 2h não aparece como 'vivo'."""
        import sqlite3
        from datetime import datetime, timedelta

        market_db.create_pipeline_run(mkt_db, "r2", "Dev")
        market_db.finish_pipeline_run(mkt_db, "r2", "done", 10)
        conn = sqlite3.connect(mkt_db)
        antigo = (datetime.now() - timedelta(hours=3)).isoformat()
        conn.execute(
            "UPDATE market_pipeline_runs SET updated_at=?, finished_at=? WHERE id='r2'",
            (antigo, antigo),
        )
        conn.commit()
        conn.close()
        assert market_db.get_pipeline_progress(mkt_db) is None
        # mas last_pipeline_run ainda o devolve (diagnóstico)
        assert market_db.last_pipeline_run(mkt_db)["id"] == "r2"


class TestProgressWrapperNoop:
    def test_run_id_none_eh_noop(self, mkt_db, monkeypatch):
        """O executor legado/testes passa run_id=None → progresso é no-op,
        sem erro e sem gravar nada."""
        import market_service

        market_service._progress_create(mkt_db, None, "x")
        market_service._progress_update(mkt_db, None, "s")
        market_service._progress_finish(mkt_db, None, "done")
        assert market_db.get_pipeline_progress(mkt_db) is None

    def test_falha_de_escrita_nao_derruba(self, mkt_db, monkeypatch):
        """progresso é conveniência: DB ilegível não pode abortar o pipeline.
        Simulamos um DB que explode no update → o wrapper segue em silêncio."""
        import market_service

        def boom(*a, **k):
            raise OSError("disco sumiu")

        monkeypatch.setattr(market_service, "update_pipeline_run", boom)
        # não deve lançar
        market_service._progress_update(mkt_db, "r", "analise", "x")
        assert True


class TestProgressEndpoint:
    def test_endpoint_devolve_none_sem_run(self, mkt_db, client):
        r = client.get("/api/market/progress")
        assert r.status_code == 200
        assert r.json()["progress"] is None

    def test_endpoint_devolve_run_ao_vivo(self, mkt_db, client):
        market_db.create_pipeline_run(mkt_db, "r3", "Dev Backend")
        market_db.update_pipeline_run(mkt_db, "r3", "analise", "IA 1/50", jobs_analyzed=1)
        r = client.get("/api/market/progress")
        assert r.status_code == 200
        data = r.json()["progress"]
        assert data["stage"] == "analise"
        assert data["status"] == "running"
        assert data["jobs_analyzed"] == 1
