"""Hardening da camada apply + contratos PII/erro (auditoria 2026-12).

Cobrem os fixes de:
- apply_service: periodo por data PARCADA (min/max lexicográfico invertia ao
  atravessar o ano) + descarte de registros não-dict no candidaturas.json
- apply_routes: PUT /api/apply/config devolve api_key SÓ mascarada (F-01);
  body JSON array vira 400 (não 500); GET /api/apply/overview corrompido → 502
- apply_runner: pidfile malformado não derruba /runs, /state e logout;
  apply ausente NÃO cria ./relatorio/runs no CWD do backend
- jsearch_routes: rate_limit_total NULL não dá 500
- logs_routes: limit/offset clampados
- cv_routes: LLM não-JSON → 502 (não 200 com análise vazia)
- ia_routes: provider_id é honrado (antes era aceito e ignorado)
- market_routes: provider 'linkedin' não é usado p/ mercado

Executar: pytest tests/test_apply_hardening.py -v
"""

import json
import os
import sqlite3
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

BACKEND_PATH = Path(__file__).parent.parent / "backend"
sys.path.insert(0, str(BACKEND_PATH))

import apply_service as asvc


def _mk_apply(tmp_path, monkeypatch, records):
    d = tmp_path / "apply"
    (d / "relatorio").mkdir(parents=True)
    (d / "relatorio" / "candidaturas.json").write_text(
        json.dumps({"candidaturas": records}), encoding="utf-8"
    )
    monkeypatch.setenv("APPLY_DIR", str(d))
    return d


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from main import app

    return TestClient(app)


# ============================================================================
# apply_service — periodo + registros não-dict
# ============================================================================


class TestPeriodoParcado:
    def test_periodo_atravessa_ano(self, tmp_path, monkeypatch):
        """'31/12/2024' vs '01/01/2025': lexicográfico inverte os dois;
        parseado, primeiro=31/12/2024, ultimo=01/01/2025."""
        _mk_apply(
            tmp_path,
            monkeypatch,
            [
                {
                    "vaga": "A",
                    "site": "Gupy",
                    "status": "enviado",
                    "data": "01/01/2025",
                    "horario": "08:00:00",
                },
                {
                    "vaga": "B",
                    "site": "Gupy",
                    "status": "enviado",
                    "data": "31/12/2024",
                    "horario": "09:00:00",
                },
            ],
        )
        periodo = asvc.apply_overview()["periodo"]
        assert periodo["primeiro"] == "31/12/2024"
        assert periodo["ultimo"] == "01/01/2025"

    def test_periodo_vazio(self, tmp_path, monkeypatch):
        _mk_apply(
            tmp_path,
            monkeypatch,
            [
                {
                    "vaga": "A",
                    "site": "Gupy",
                    "status": "enviado",
                    "data": "",
                    "horario": "08:00:00",
                },
            ],
        )
        assert asvc.apply_overview()["periodo"] == {"primeiro": None, "ultimo": None}


class TestRegistrosNaoDict:
    def test_nao_dict_descartado_sem_crash(self, tmp_path, monkeypatch):
        """Registros malformados (string/num) não podem derrubar .get() nos
        leitores — descarte, não 500."""
        _mk_apply(
            tmp_path,
            monkeypatch,
            [
                {
                    "vaga": "A",
                    "site": "Gupy",
                    "status": "enviado",
                    "data": "01/01/2026",
                    "horario": "08:00:00",
                },
                "lixo que não é registro",
                42,
            ],
        )
        ov = asvc.apply_overview()
        assert ov["total"] == 1
        assert ov["por_bucket"]["sucesso"] == 1
        page = asvc.apply_applications()
        assert page["total"] == 1
        assert page["items"][0]["vaga"] == "A"


# ============================================================================
# apply_routes — contratos HTTP
# ============================================================================


class TestApplyRoutesHardening:
    def test_put_config_maska_api_key(self, tmp_path, monkeypatch, client):
        """F-01: o PUT devolve o cfg com api_key restaurada — a resposta deve
        sair Mascarada (contrato do módulo: 'api_key só sai mascarada')."""
        import apply_admin

        d = _mk_apply(tmp_path, monkeypatch, [])
        cfg_path = d / "config.yaml"
        import yaml

        cfg_path.write_text(
            yaml.safe_dump(
                {
                    "ia": {
                        "ativo": "g",
                        "providers": [
                            {
                                "id": "g",
                                "nome": "Groq",
                                "tipo": "openai",
                                "base_url": "https://api.groq.com/openai/v1",
                                "api_key": "sk-supersegredo123",
                                "modelo": "llama",
                                "temperatura": 0.5,
                                "max_tokens": 500,
                            },
                        ],
                    },
                }
            ),
            encoding="utf-8",
        )
        payload = {
            "ia": {
                "ativo": "g",
                "providers": [
                    {
                        "id": "g",
                        "nome": "Groq",
                        "tipo": "openai",
                        "base_url": "https://api.groq.com/openai/v1",
                        "api_key": "",
                        "modelo": "llama",
                    },
                ],
            },
        }
        r = client.put("/api/apply/config", json=payload)
        assert r.status_code == 200
        provs = r.json()["ia"]["providers"]
        assert provs[0].get("api_key_masked")
        assert "api_key" not in provs[0], "a chave em texto puro vazou no response do PUT"
        # A fonte de verdade no disco continua com a chave real (os bots leem)
        assert apply_admin.load_config()["ia"]["providers"][0]["api_key"] == "sk-supersegredo123"

    @pytest.mark.parametrize("rota", ["/api/apply/run", "/api/apply/stop", "/api/apply/login"])
    def test_body_array_vira_400(self, tmp_path, monkeypatch, client, rota):
        """Body JSON array válido ([]) antes dava AttributeError → 500; agora 400."""
        _mk_apply(tmp_path, monkeypatch, [])
        r = client.post(rota, content="[]", headers={"Content-Type": "application/json"})
        assert r.status_code == 400

    def test_overview_corrompido_vira_502(self, tmp_path, monkeypatch, client):
        d = _mk_apply(tmp_path, monkeypatch, [])
        (d / "relatorio" / "candidaturas.json").write_text("{corrompido", encoding="utf-8")
        r = client.get("/api/apply/overview")
        assert r.status_code == 502


# ============================================================================
# apply_runner — pidfiles e ausência do apply
# ============================================================================


class TestRunnerHardening:
    def test_pidfile_sem_pid_nao_derruba(self, tmp_path, monkeypatch, client):
        d = _mk_apply(tmp_path, monkeypatch, [])
        runs = d / "relatorio" / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        (runs / "gupy.json").write_text(json.dumps({"started_at": "x"}), encoding="utf-8")
        (runs / "indeed-login.json").write_text(json.dumps({"pid": "abc"}), encoding="utf-8")
        r = client.get("/api/apply/runs")
        assert r.status_code == 200
        assert r.json()["gupy"]["running"] is False
        r2 = client.get("/api/apply/login/indeed")
        assert r2.status_code == 200
        assert r2.json()["estado"] == "indeterminado"

    def test_apply_ausente_nao_cria_diretorio(self, tmp_path, monkeypatch, client):
        """GET /api/apply/runs com apply inexistente deve responder 'inativo'
        — e NUNCA criar ./relatorio/runs no CWD do backend (quebrava o
        comportamento documentado no deploy Docker)."""
        monkeypatch.setenv("APPLY_DIR", str(tmp_path / "naoexiste"))
        monkeypatch.chdir(tmp_path)
        r = client.get("/api/apply/runs")
        assert r.status_code == 200
        assert all(v["running"] is False for v in r.json().values())
        assert not (tmp_path / "relatorio").exists()


# ============================================================================
# jsearch / logs — guards
# ============================================================================


class TestJSearchNullTotal:
    def test_total_null_nao_da_500(self, tmp_path, monkeypatch, client):
        import market_db

        db = tmp_path / "market.db"
        market_db.init_market_db(str(db))
        conn = sqlite3.connect(db)
        conn.execute(
            "INSERT INTO jsearch_keys (id, key_hash, key_prefix, description, "
            "rate_limit_total, rate_limit_remaining, status, last_error, last_tested, created_at) "
            "VALUES (1, 'h', 'sk-…', 'legada', NULL, 150, 'ok', NULL, NULL, '2026-01-01T00:00:00')"
        )
        conn.commit()
        conn.close()
        monkeypatch.setattr("market_db.DB_FILE", db)
        r = client.get("/api/jsearch/keys")
        assert r.status_code == 200
        assert r.json()["keys"][0]["used"] is None


class TestLogsClamp:
    def test_limit_clampa(self, client):
        r = client.get("/api/logs", params={"limit": 9_999_999})
        assert r.status_code == 200
        assert len(r.json()["logs"]) <= 1000


# ============================================================================
# cv_routes — LLM não-JSON vira 502 (não 200 com análise vazia)
# ============================================================================


class TestCVRawJson:
    def _post_semantic(self, client, monkeypatch, content):
        class _Msg:
            pass

        class _Resp:
            pass

        msg = _Msg()
        msg.content = content
        choice = _Resp()
        choice.message = msg
        resp = _Resp()
        resp.choices = [choice]
        fake_client = MagicMock()
        fake_client.chat.completions.create.return_value = resp
        monkeypatch.setattr(
            "cv_routes._extract_cv_text", lambda *a, **kw: ("texto do cv", "mock", False)
        )
        monkeypatch.setattr(
            "cv_routes._resolve_key_and_client",
            lambda *a, **kw: (fake_client, "sk-x", "modelo-x", "http://x"),
        )
        return client.post(
            "/api/cv/semantic-fit",
            files={"cv_file": ("cv.txt", b"texto", "text/plain")},
            data={
                "job_description": "vaga de dev backend com mais de quarenta caracteres",
                "api_url": "",
            },
        )

    def test_resposta_nao_json_vira_502(self, client, monkeypatch):
        r = self._post_semantic(client, monkeypatch, "isso não é JSON, só texto")
        assert r.status_code == 502

    def test_resposta_json_valida_vira_200(self, client, monkeypatch):
        ok = json.dumps({"requisitos": [], "gap_resumido": "x", "sugestoes_de_reescrita": []})
        r = self._post_semantic(client, monkeypatch, ok)
        assert r.status_code == 200


# ============================================================================
# ia_routes — provider_id é honrado (antes: aceito e ignorado)
# ============================================================================


class TestIaAnalyzeProviderId:
    def test_provider_id_chega_no_resolver(self, client, monkeypatch):
        spy = MagicMock(return_value=(None, None, None, None))
        monkeypatch.setattr("ia_routes._resolve_key_and_client", spy)
        r = client.post("/api/ia/analyze", data={"content": "analise isto", "provider_id": "p1"})
        assert r.status_code == 400  # resolver devolveu None → chave ausente
        assert spy.call_args.args[0] == "p1", "provider_id ainda está sendo ignorado"


# ============================================================================
# market_routes — provider 'linkedin' não habilita mercado
# ============================================================================


class TestMarketUsedFor:
    def test_provider_linkedin_nao_usado_no_mercado(self, client, monkeypatch):
        trivor_ias = json.dumps(
            [
                {
                    "id": "pl",
                    "name": "Linkedin",
                    "provider": "openai",
                    "apiKey": "sk-link",
                    "apiUrl": "https://api.openai.com/v1",
                    "modelName": "gpt-4o",
                    "usedFor": "linkedin",
                }
            ]
        )
        spy = MagicMock()
        monkeypatch.setattr("market_routes.run_market_analysis", spy)
        with patch.dict(os.environ, {"TRIVOR_IAS": trivor_ias, "OPENAI_API_KEY": ""}):
            r = client.post(
                "/api/market/analyze",
                data={"provider_id": "pl", "job_title": "dev"},
            )
        assert r.status_code == 400, "provider dedicado a linkedin não deve alimentar o mercado"
        assert spy.call_count == 0
