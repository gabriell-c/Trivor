"""Testes da seam única de credenciais LLM (F1 do roadmap de refator).

Garantem que: (a) a cadeia provider_id → form → env → pool-salvo funciona
por `tool`; (b) as políticas estrita/permissiva se comportam como o
contrato; (c) UMA tabela (llm_core._BLOCKED_USED_FOR) comanda TODAS as
rotas — a regra "provider dedicado a X não alimenta Y" muda em 1 lugar.

Executar: pytest tests/test_llm_seam.py -v
"""

import json
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

BACKEND_PATH = Path(__file__).parent.parent / "backend"
sys.path.insert(0, str(BACKEND_PATH))

import llm_core
from llm_core import resolve_llm_credentials

ALL_PROVIDER = {
    "id": "p-all",
    "name": "All",
    "provider": "openai",
    "apiKey": "sk-all",
    "apiUrl": "https://api.openai.com/v1",
    "modelName": "gpt-4o",
    "usedFor": "all",
}
MKT_PROVIDER = {**ALL_PROVIDER, "id": "p-mkt", "apiKey": "sk-mkt", "usedFor": "market"}
CV_PROVIDER = {**ALL_PROVIDER, "id": "p-cv", "apiKey": "sk-cv", "usedFor": "curriculo"}
LN_PROVIDER = {**ALL_PROVIDER, "id": "p-ln", "apiKey": "sk-ln", "usedFor": "linkedin"}


@pytest.fixture
def env_clean(monkeypatch):
    monkeypatch.setenv("TRIVOR_IAS", "[]")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("OPENAI_BASE_URL", "")
    return monkeypatch


def _ias(monkeypatch, *providers):
    monkeypatch.setenv("TRIVOR_IAS", json.dumps(list(providers)))


class TestCadeiaUnica:
    def test_provider_all_vale_para_todas(self, env_clean, monkeypatch):
        _ias(monkeypatch, ALL_PROVIDER)
        for tool in ("curriculo", "linkedin", "market"):
            c = resolve_llm_credentials(tool, "p-all")
            assert c is not None and c.key == "sk-all", f"{tool} não usou o provider 'all'"

    def test_provider_dedicado_nao_vaza_entre_ferramentas(self, env_clean, monkeypatch):
        """provider 'market' NUNCA alimenta CV/LinkedIn; 'curriculo' alimenta
        LinkedIn (fallback documentado) mas NUNCA o mercado — tudo via a MESMA
        tabela _BLOCKED_USED_FOR. 'Não vazar' = o resultado NUNCA é a chave
        do provider bloqueado (a cadeia cai no pool salvo, que é outra coisa)."""
        _ias(monkeypatch, MKT_PROVIDER, CV_PROVIDER, LN_PROVIDER)
        # p-mkt bloqueado p/ CV e LinkedIn → o que chega vem do pool, não do mkt
        assert resolve_llm_credentials("curriculo", "p-mkt").key == "sk-cv"
        assert resolve_llm_credentials("linkedin", "p-mkt").key == "sk-cv"
        assert resolve_llm_credentials("market", "p-mkt").key == "sk-mkt"  # habilitado
        assert resolve_llm_credentials("linkedin", "p-cv").key == "sk-cv"  # reuso doc.
        assert resolve_llm_credentials("curriculo", "p-cv").key == "sk-cv"
        # p-cv bloqueado p/ market → o que chega é o pool market, nunca sk-cv
        assert resolve_llm_credentials("market", "p-cv").key == "sk-mkt"
        assert resolve_llm_credentials("linkedin", "p-ln").key == "sk-ln"

    def test_form_vence_env_e_env_vence_pool(self, env_clean, monkeypatch):
        _ias(monkeypatch, MKT_PROVIDER)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
        assert resolve_llm_credentials("market", form_key="sk-form").key == "sk-form"
        assert resolve_llm_credentials("market").key == "sk-env"  # env > pool salvo
        monkeypatch.setenv("OPENAI_API_KEY", "")
        assert resolve_llm_credentials("market").key == "sk-mkt"  # pool salvo

    def test_tritivo_sem_chave_nenhuma_da_none(self, env_clean):
        assert resolve_llm_credentials("curriculo") is None

    def test_trivor_ias_invalido_eh_ignorado_sem_crash(self, env_clean, monkeypatch):
        monkeypatch.setenv("TRIVOR_IAS", "{isso não é json")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
        assert resolve_llm_credentials("market").key == "sk-env"


class TestPoliticaEstrita:
    def test_provider_ausente_vira_404(self, env_clean, monkeypatch):
        _ias(monkeypatch, ALL_PROVIDER)
        with pytest.raises(HTTPException) as e:
            resolve_llm_credentials("curriculo", "inexistente", strict=True)
        assert e.value.status_code == 404

    def test_provider_bloqueado_vira_400(self, env_clean, monkeypatch):
        _ias(monkeypatch, MKT_PROVIDER)
        with pytest.raises(HTTPException) as e:
            resolve_llm_credentials("curriculo", "p-mkt", strict=True)
        assert e.value.status_code == 400

    def test_provider_sem_chave_vira_400(self, env_clean, monkeypatch):
        _ias(monkeypatch, {**ALL_PROVIDER, "apiKey": ""})
        with pytest.raises(HTTPException) as e:
            resolve_llm_credentials("curriculo", "p-all", strict=True)
        assert e.value.status_code == 400

    def test_permissivo_nao_levanta(self, env_clean, monkeypatch):
        _ias(monkeypatch, MKT_PROVIDER)
        assert resolve_llm_credentials("curriculo", "p-mkt", strict=False) is None


class TestMudancaEmUmLugar:
    """O ponto todo da F1: mover UMA regra reflete em TODAS as rotas."""

    def test_abrir_mercado_para_cv_altera_somente_a_regra(self, env_clean, monkeypatch):
        _ias(monkeypatch, CV_PROVIDER)
        # mercado não tem provider habilitado e pool 'market' vazio → None
        assert resolve_llm_credentials("market", "p-cv") is None
        # 'mudar a regra' = editar a tabela em 1 lugar:
        monkeypatch.setitem(llm_core._BLOCKED_USED_FOR, "market", ("none",))
        assert resolve_llm_credentials("market", "p-cv").key == "sk-cv"
        # as outras ferramentas não mudam: p-mkt ainda não vaza p/ CV
        # (o que chega é o pool curriculo — sk-cv — e NUNCA sk-mkt)
        assert resolve_llm_credentials("curriculo", "p-mkt", strict=False).key == "sk-cv"
