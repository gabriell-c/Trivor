"""Testes da autenticação opcional por token (F6a) — backend/auth.py + middleware.

Garantem o contrato:
- Sem `TRIVOR_AUTH_TOKEN` no env → tudo aberto (zero mudança do fluxo de hoje).
- Com o token → rota protegida exige o header (401 sem ele, 200 com).
- Allowlist (health/docs/openapi/favicon) continua aberta mesmo com o token.
- `secrets.compare_digest` (sem timing attack): token errado → 401.

Executar: pytest tests/test_auth_token.py -v
"""

import sys
from pathlib import Path

BACKEND_PATH = Path(__file__).parent.parent / "backend"
sys.path.insert(0, str(BACKEND_PATH))

import auth
import main
from fastapi.testclient import TestClient


def _client():
    return TestClient(main.app, raise_server_exceptions=False)


def test_sem_token_no_env_tudo_aberto(monkeypatch):
    monkeypatch.delenv("TRIVOR_AUTH_TOKEN", raising=False)
    c = _client()
    # rota de negócio (protegida em princípio) responde sem header
    r = c.get("/api/logs")
    assert r.status_code in (200, 500), "sem token o app deve abrir como hoje"
    assert c.get("/health").status_code == 200


def test_token_ativo_bloqueia_sem_header(monkeypatch):
    monkeypatch.setenv("TRIVOR_AUTH_TOKEN", "segredo-x1")
    c = _client()
    r = c.get("/api/logs")
    assert r.status_code == 401, "rota protegida sem o token deve dar 401"


def test_token_ativo_abre_com_header_correto(monkeypatch):
    monkeypatch.setenv("TRIVOR_AUTH_TOKEN", "segredo-x1")
    c = _client()
    r = c.get("/api/logs", headers={"X-Trivor-Token": "segredo-x1"})
    assert r.status_code == 200
    # via Bearer também
    r2 = c.get("/api/logs", headers={"Authorization": "Bearer segredo-x1"})
    assert r2.status_code == 200


def test_token_errado_401(monkeypatch):
    monkeypatch.setenv("TRIVOR_AUTH_TOKEN", "segredo-x1")
    c = _client()
    assert c.get("/api/logs", headers={"X-Trivor-Token": "errado"}).status_code == 401


def test_allowlist_aberta_mesmo_com_token(monkeypatch):
    monkeypatch.setenv("TRIVOR_AUTH_TOKEN", "segredo-x1")
    c = _client()
    assert c.get("/health").status_code == 200, "/health é o probe do container"
    assert c.get("/docs").status_code == 200
    assert c.get("/openapi.json").status_code == 200


def test_post_tambem_protegido(monkeypatch):
    monkeypatch.setenv("TRIVOR_AUTH_TOKEN", "segredo-x1")
    c = _client()
    # POST numa rota de negócio (corpo inválido, mas auth antes do body)
    r = c.post("/api/ia/analyze", json={"x": 1})
    assert r.status_code == 401
    r2 = c.post("/api/ia/analyze", json={"x": 1}, headers={"X-Trivor-Token": "segredo-x1"})
    assert r2.status_code != 401, "com o token a rota deve processar (não 401)"


def test_cors_prelight_sober_do_auth(monkeypatch):
    """Um preflight OPTIONS NÃO exige token (CORS é mais externo que o auth)."""
    monkeypatch.setenv("TRIVOR_AUTH_TOKEN", "segredo-x1")
    c = _client()
    r = c.options(
        "/api/logs",
        headers={"Origin": "http://127.0.0.1:3000", "Access-Control-Request-Method": "GET"},
    )
    # preflight não devolve 401 de auth (o CORS responde)
    assert r.status_code != 401


def test_helpers_auth_unitarios():
    # token_valido: sem token esperado → True (modo desligado)
    assert auth.token_valido("qualquer", "") is True
    assert auth.token_valido("abc", "abc") is True
    assert auth.token_valido("abc", "xyz") is False
    assert auth.token_valido(None, "abc") is False

    # extrair do header
    class _Req:
        def __init__(self, h):
            self.headers = h

    assert auth.extrair_token_fornecido(_Req({"Authorization": "Bearer t"})) == "t"
    assert auth.extrair_token_fornecido(_Req({"authorization": "bearer t"})) == "t"
    assert auth.extrair_token_fornecido(_Req({"X-Trivor-Token": "u"})) == "u"
    assert auth.extrair_token_fornecido(_Req({})) is None
    # allowlist
    assert auth.caminho_sempre_aberto("/health") is True
    assert auth.caminho_sempre_aberto("/api/logs") is False
