"""
Testes unitários para market_service.py
"""

import json
import sqlite3
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Add backend to path
BACKEND_PATH = Path(__file__).parent.parent / "backend"
sys.path.insert(0, str(BACKEND_PATH))

import market_service as ms


@pytest.fixture
def no_jsearch_env(monkeypatch):
    """Isola a var de ambiente: o pool de busca do generate_mock considera
    JSEARCH_API_KEY (definível no .env). Sem isolar, um .env da máquina do
    dev com a chave dispararia fetches HTTP reais (e consumo de créditos)."""
    monkeypatch.delenv("JSEARCH_API_KEY", raising=False)


# ============================================================================
# normalize_term
# ============================================================================


class TestNormalizeTerm:
    def test_simple_word(self):
        assert ms.normalize_term("python") == "Python"

    def test_multiple_words(self):
        assert ms.normalize_term("machine learning") == "Machine Learning"

    def test_already_capitalized(self):
        assert ms.normalize_term("React") == "React"

    def test_extra_whitespace(self):
        assert ms.normalize_term("  java  ") == "Java"

    def test_empty(self):
        assert ms.normalize_term("") == ""


# ============================================================================
# _detect_job_seniority
# ============================================================================


class TestDetectJobSeniority:
    def test_senior_keywords(self):
        assert ms._detect_job_seniority("senior developer needed") == "sênior"
        assert ms._detect_job_seniority("staff engineer role") == "sênior"
        assert ms._detect_job_seniority("arquiteto de software") == "sênior"
        assert ms._detect_job_seniority("lead developer") == "sênior"

    def test_pleno_keywords(self):
        assert ms._detect_job_seniority("pleno developer") == "pleno"
        assert ms._detect_job_seniority("middle engineer") == "pleno"

    def test_junior_keywords(self):
        assert ms._detect_job_seniority("junior developer") == "júnior"
        assert ms._detect_job_seniority("estagiário de ti") == "júnior"
        assert ms._detect_job_seniority("intern position") == "júnior"

    def test_no_match(self):
        assert ms._detect_job_seniority("programador full stack") == ""

    def test_senior_takes_priority(self):
        assert ms._detect_job_seniority("senior or junior developer") == "sênior"


# ============================================================================
# _keyword_score
# ============================================================================


class TestKeywordScore:
    def test_basic_match(self):
        score = ms._keyword_score(
            "python django rest api developer", "Developer", ["Python", "Django"], "Pleno", "Remoto"
        )
        assert score > 0

    def test_no_match_keeps_base(self):
        # Design permissivo: a base é 1 e "nunca zera por falta de palavra
        # exata" — a decisão de relevância fica com a IA.
        score = ms._keyword_score(
            "cooking recipe blogger", "Developer", ["Python", "Django"], "Pleno", "Remoto"
        )
        assert score == 1

    def test_seniority_mismatch_not_rejected(self):
        # Senioridade virou bônus (nunca rejeita): mesmo com nível
        # desalinhado, a vaga passa para a IA decidir.
        score = ms._keyword_score(
            "júnior developer python", "Developer", ["Python"], "Sênior", "Remoto"
        )
        assert score > 0


# ============================================================================
# _pre_filter_jobs
# ============================================================================


class TestPreFilterJobs:
    def _make_job(
        self,
        title="Python Developer",
        company="Tech",
        desc="Python Django developer needed",
        location="São Paulo",
        modality="Presencial",
    ):
        return ("test-1", title, company, desc, location, modality, "LinkedIn", "")

    def test_filters_by_keyword(self):
        jobs = [self._make_job()]
        result = ms._pre_filter_jobs(jobs, ["Python"], "Pleno", "São Paulo", [], max_jobs=10)
        assert len(result) == 1

    def test_permissive_keywords_pass_to_ai(self):
        # Com score base permissivo (1), vaga de stack diferente NÃO é
        # descartada pelo pré-filtro — ela segue para a IA decidir relevância.
        # (O pré-filtro rejeita só por keyword negativa, nacionalidade,
        # localização e modalidade.)
        jobs = [self._make_job(title="Java Developer", desc="Java developer needed")]
        result = ms._pre_filter_jobs(jobs, ["Python"], "Pleno", "São Paulo", [], max_jobs=10)
        assert len(result) == 1

    def test_negative_keywords(self):
        jobs = [
            self._make_job(desc="Python developer"),
            self._make_job(desc="Python manager position"),
        ]
        result = ms._pre_filter_jobs(
            jobs, ["Python"], "Pleno", "São Paulo", ["manager"], max_jobs=10
        )
        assert len(result) == 1

    def test_max_jobs_limit(self):
        jobs = [self._make_job() for _ in range(50)]
        result = ms._pre_filter_jobs(jobs, ["Python"], "Pleno", "São Paulo", [], max_jobs=5)
        assert len(result) <= 5

    def test_empty_jobs(self):
        result = ms._pre_filter_jobs([], ["Python"], "Pleno", "São Paulo", [], max_jobs=10)
        assert result == []


# ============================================================================
# init_market_db
# ============================================================================


class TestInitMarketDb:
    def test_creates_tables(self, tmp_path):
        db_file = str(tmp_path / "test_market.db")
        ms.init_market_db(db_file)
        conn = sqlite3.connect(db_file)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {r[0] for r in cursor.fetchall()}
        conn.close()
        assert "market_raw_jobs" in tables
        assert "market_jobs" in tables
        assert "market_reports" in tables

    def test_called_twice_no_error(self, tmp_path):
        db_file = str(tmp_path / "test_market2.db")
        ms.init_market_db(db_file)
        ms.init_market_db(db_file)  # Should not raise


# ============================================================================
# generate_mock_jobs_if_empty
# ============================================================================


class TestGenerateMockJobsIfEmpty:
    def test_no_keys_leaves_base_empty(self, tmp_path, no_jsearch_env):
        # Sem chave JSearch, a função não fabrica dados: a base permanece
        # vazia (contrato atual — "sem dados fabricados").
        db_file = str(tmp_path / "test_mock.db")
        ms.init_market_db(db_file)
        ms.generate_mock_jobs_if_empty(db_file, "Python Dev")
        conn = sqlite3.connect(db_file)
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM market_raw_jobs")
        count = cursor.fetchone()[0]
        conn.close()
        assert count == 0

    def test_idempotent_without_keys(self, tmp_path, no_jsearch_env):
        # Executar duas vezes sem chaves segue sem inserir nada.
        db_file = str(tmp_path / "test_mock_dup.db")
        ms.init_market_db(db_file)
        ms.generate_mock_jobs_if_empty(db_file, "Python Dev")
        ms.generate_mock_jobs_if_empty(db_file, "Python Dev")
        conn = sqlite3.connect(db_file)
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM market_raw_jobs")
        count = cursor.fetchone()[0]
        conn.close()
        assert count == 0


# ============================================================================
# heuristic_extract
# ============================================================================


class TestHeuristicExtract:
    def test_returns_dict_not_none(self):
        """Critical: must not return None even when AI fails"""
        result = ms.heuristic_extract("Test description")
        assert result is not None
        assert isinstance(result, dict)

    def test_basic_extraction(self):
        job_text = """
        Developer Python Pleno
        Requisitos: Python, Django, PostgreSQL
        Diferencial: AWS, Docker
        Nível: Pleno
        """
        result = ms.heuristic_extract(job_text)
        assert isinstance(result, dict)
        assert "is_relevant" in result
        assert "requirements" in result
        assert "role_level" in result

    def test_empty_text(self):
        result = ms.heuristic_extract("")
        assert isinstance(result, dict)
        assert result.get("is_relevant") is False


# ============================================================================
# run_market_analysis (with mocked AI)
# ============================================================================


class TestRunMarketAnalysis:
    def _make_mock_response(self, content=None):
        if content is None:
            # extract_jobs_batched espera JSON array
            content = json.dumps(
                [
                    {
                        "is_relevant": True,
                        "role_level": "Pleno",
                        "exp_years_min": 2,
                        "exp_years_max": 5,
                        "requirements": ["Python", "Django"],
                        "nice_to_have": ["AWS"],
                        "certifications": [],
                        "soft_skills": ["trabalho em equipe"],
                        "salary_min": 6000,
                        "salary_max": 10000,
                        "currency": "BRL",
                    }
                ]
            )
        mock_message = MagicMock()
        mock_message.content = content
        mock_choice = MagicMock()
        mock_choice.message = mock_message
        mock = MagicMock()
        mock.choices = [mock_choice]
        return mock

    @patch("market_service.OpenAI")
    def test_basic_analysis(self, mock_openai, tmp_path, no_jsearch_env):
        db_file = str(tmp_path / "test_analysis.db")
        ms.init_market_db(db_file)
        ms.generate_mock_jobs_if_empty(db_file, "Python Dev")

        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = self._make_mock_response()
        mock_openai.return_value = mock_client

        result = ms.run_market_analysis(
            db_file=db_file,
            client=mock_client,
            selected_model="gpt-4o",
            job_title="Python Dev",
            target_stack="Python, Django",
            seniority="Pleno",
            location="São Paulo",
            time_window="30 dias",
            jsearch_api_keys=[],
        )
        assert result is not None
        assert "summary" in result
        assert "statistics" in result
        assert "sample_jobs" in result

    @patch("market_service.generate_mock_jobs_if_empty")
    @patch("market_service.OpenAI")
    def test_empty_db(self, mock_openai, mock_generate, tmp_path):
        db_file = str(tmp_path / "test_empty.db")
        ms.init_market_db(db_file)
        # No jobs generated

        mock_client = MagicMock()
        mock_openai.return_value = mock_client

        result = ms.run_market_analysis(
            db_file=db_file,
            client=mock_client,
            selected_model="gpt-4o",
            job_title="Python Dev",
            target_stack="Python",
            seniority="Pleno",
            location="São Paulo",
            time_window="30 dias",
            jsearch_api_keys=[],
        )
        assert result["summary"]["total_jobs_scanned"] == 0

    @patch("market_service.OpenAI")
    def test_fallback_heuristic_on_ai_failure(self, mock_openai, tmp_path, no_jsearch_env):
        db_file = str(tmp_path / "test_fallback.db")
        ms.init_market_db(db_file)
        ms.generate_mock_jobs_if_empty(db_file, "Python Dev")

        # AI fails
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = Exception("AI down")
        mock_openai.return_value = mock_client

        result = ms.run_market_analysis(
            db_file=db_file,
            client=mock_client,
            selected_model="gpt-4o",
            job_title="Python Dev",
            target_stack="Python",
            seniority="Pleno",
            location="São Paulo",
            time_window="30 dias",
            jsearch_api_keys=[],
        )
        # Should still return a valid report using heuristic fallback
        assert result is not None
        assert "summary" in result


# ============================================================================
# _apply_reports_retention
# ============================================================================


class TestReportsRetention:
    """market_reports era ilimitada (55 relatórios = 8MB de BLOB). A retenção
    mantém só as _REPORTS_KEEP_LAST análises mais recentes, na ordem de
    inserção (rowid)."""

    @pytest.fixture
    def db(self, tmp_path):
        db_file = tmp_path / "market_test.db"
        ms.init_market_db(db_file)
        conn = sqlite3.connect(str(db_file))
        yield conn
        conn.close()

    def _insert(self, conn, n):
        cur = conn.cursor()
        for i in range(n):
            cur.execute(
                "INSERT INTO market_reports (id, job_title, report_data, created_at) VALUES (?, ?, ?, ?)",
                (f"r{i}", f"job{i}", "x" * 100, "2026-01-01T00:00:00"),
            )
        conn.commit()

    def test_keeps_most_recent_rows(self, db, monkeypatch):
        monkeypatch.setattr(ms, "_REPORTS_KEEP_LAST", 3)
        self._insert(db, 5)
        cur = db.cursor()
        ms._apply_reports_retention(cur)
        db.commit()
        remaining = [r[0] for r in cur.execute("SELECT id FROM market_reports ORDER BY rowid")]
        assert remaining == ["r2", "r3", "r4"]

    def test_noop_when_under_cap(self, db, monkeypatch):
        monkeypatch.setattr(ms, "_REPORTS_KEEP_LAST", 10)
        self._insert(db, 3)
        cur = db.cursor()
        ms._apply_reports_retention(cur)
        db.commit()
        assert cur.execute("SELECT COUNT(*) FROM market_reports").fetchone()[0] == 3


# ============================================================================
# L5 — single-flight do pipeline (MarketPipelineRunningError)
# ============================================================================


class TestSingleFlight:
    def test_parallel_run_raises(self, monkeypatch):
        """Dois pipelines em paralelo: o segundo recebe MarketPipelineRunningError
        (a rota converte p/ 409) — antes, o DELETE + re-coleta do segundo
        apagava o estado do primeiro.
        After the first run finishes, the lock must be released (try/finally)."""
        import threading
        import time

        liberar = threading.Event()

        def bloqueado(*a, **k):
            liberar.wait(timeout=5)
            return {"summary": {}}

        monkeypatch.setattr(ms, "_executar_pipeline_mercado", bloqueado)
        args = {
            "db_file": "/tmp/nao_usado.db",
            "client": None,
            "selected_model": "m",
            "job_title": "x",
            "target_stack": "y",
            "seniority": "Pleno",
            "location": "br",
            "time_window": "90 dias",
        }

        t = threading.Thread(target=lambda: ms.run_market_analysis(**args))
        t.start()
        # Espera o primeiro run segurar a lock
        deadline = time.time() + 5
        while not ms._pipeline_em_andamento and time.time() < deadline:
            time.sleep(0.01)
        assert ms._pipeline_em_andamento

        # O segundo run deve ser recusado na hora (sem fila)
        with pytest.raises(ms.MarketPipelineRunningError):
            ms.run_market_analysis(**args)

        liberar.set()
        t.join(timeout=5)
        # Lock liberada após o termino — um novo pipeline roda normalmente
        assert ms.run_market_analysis(**args) == {"summary": {}}
        assert not ms._pipeline_em_andamento


# ============================================================================
# L8 — uso JSearch por chave real (market_db._update_jsearch_usage)
# ============================================================================


class TestJSearchUsage:
    def test_sem_limit_manter_total_conhecido(self, tmp_path):
        """Sem header x-ratelimit-limit real, o total conhecido na linha é
        preservado — antes o upsert sobrescrevia sempre para 200."""
        from market_db import _update_jsearch_usage

        db = str(tmp_path / "u.db")
        ms.init_market_db(db)
        _update_jsearch_usage(db, "kk-a", 5, 100)
        _update_jsearch_usage(db, "kk-a", 3)  # sem limit → mantém 100
        conn = sqlite3.connect(db)
        total, remaining = conn.execute(
            "SELECT rate_limit_total, rate_limit_remaining FROM jsearch_keys"
        ).fetchone()
        conn.close()
        assert total == 100
        assert remaining == 3

    def test_linha_por_chave_real(self, tmp_path, no_jsearch_env, monkeypatch):
        """Cada chave real ganha sua linha no DB — antes todo o uso era
        atribuido a valid_keys[0]."""
        import hashlib

        import market_jsearch as mj

        db = str(tmp_path / "u2.db")
        ms.init_market_db(db)

        def fake_fetch(q, **k):
            jobs = [
                {
                    "job_id": "j1",
                    "title": "Dev",
                    "company": "X",
                    "location": "SP",
                    "description": "x",
                    "modality": "remoto",
                    "source": "jsearch",
                    "source_url": "",
                }
            ]
            return jobs, {"kk-a": (10, 100), "kk-b": (50, None)}

        monkeypatch.setattr(mj, "_fetch_jsearch_jobs", fake_fetch)
        monkeypatch.setattr(mj.time, "sleep", lambda s: None)  # sem delays de IP
        mj.generate_mock_jobs_if_empty(db, "Dev", jsearch_api_keys=["kk-a", "kk-b"])

        conn = sqlite3.connect(db)
        linhas = {
            h: (t, r)
            for h, t, r in conn.execute(
                "SELECT key_hash, rate_limit_total, rate_limit_remaining FROM jsearch_keys"
            )
        }
        conn.close()

        def h(k):
            return hashlib.sha256(k.encode()).hexdigest()[:16]

        # 2 chaves → 2 linhas, cada uma com o seu uso
        assert len(linhas) == 2
        assert linhas[h("kk-a")] == (100, 10)
        assert linhas[h("kk-b")][1] == 50


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
