"""Autenticação opcional por token (F6a do roadmap de refatoração).

Modelo de ameaça de hoje: o Trivor roda em localhost num PC único, então
o backend confia em "só o dono da máquina acessa". Em alguns cenários
(Docker exposto na rede, dev server com TRIVOR_ALLOW_LAN) isso abre a
API. O modo `TRIVOR_AUTH_TOKEN` adiciona um Bearer token obrigatório em
todas as rotas protegidas, sem mudar nada quando não é configurado.

Regras (opt-in, protege por padrão quando ativo):
- `TRIVOR_AUTH_TOKEN` ausente/vazio → middleware é no-op (zero mudança).
- Definido → toda rota fora da allowlist exige `Authorization: Bearer
  <token>` OU o header `X-Trivor-Token: <token>`.
- `secrets.compare_digest` evita ataque de timing.
- Allowlist (sempre aberta): `/health`, `/docs`, `/redoc`, `/openapi.json`
  e favicon — o health probe do container não deve exigir o token.

O valor do token vem do ambiente (nunca persistido em disco). O cliente
(frontend) envia no header quando o modo estiver ativo.
"""

from __future__ import annotations

import os
import secrets

# Caminhos SEMPRE abertos mesmo com TRIVOR_AUTH_TOKEN ativo (health probe
# do container + docs de dev). Tudo o resto exige o token quando ativo.
_SEMPRE_ABERTOS = {
    "/health",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/favicon.ico",
    "/favicon.png",
}


def token_configurado() -> str:
    """Retorna o token esperado (ou '' quando o modo está desligado).

    Lê do ambiente no momento da chamada — um teste pode setar/remover
    `TRIVOR_AUTH_TOKEN` e o middleware reflete na próxima requisição."""
    return (os.getenv("TRIVOR_AUTH_TOKEN") or "").strip()


def token_valido(fornecido: str | None, esperado: str) -> bool:
    """Compara em tempo constante. `esperado` vazio = modo desligado →
    qualquer valor é aceito (o middleware só chama isto quando ativo)."""
    if not esperado:
        return True
    if not fornecido:
        return False
    return secrets.compare_digest(fornecido.encode("utf-8"), esperado.encode("utf-8"))


def _get_ci(headers, nome: str) -> str | None:
    """Busca de header case-insensitive.

    O `request.headers` do Starlette JÁ é case-insensitive (chamar com
    'authorization' sempre funciona em produção). Este helper existe para
    dicts simples (testes/proxies) — tenta o nome como veio e as variantes
    maiúsculas/minúsculas conhecidas dos dois headers de auth."""
    v = headers.get(nome)
    if v:
        return v
    variantes = (
        ("authorization", "Authorization", "AUTHORIZATION")
        if nome.lower() == "authorization"
        else ("x-trivor-token", "X-Trivor-Token", "X-TRIVOR-TOKEN")
    )
    for k in variantes:
        v = headers.get(k)
        if v:
            return v
    return None


def extrair_token_fornecido(request) -> str | None:
    """Lê o token do header de uma request Starlette/FastAPI:
    `Authorization: Bearer <t>` ou `X-Trivor-Token: <t>`."""
    auth = _get_ci(request.headers, "authorization")
    if auth:
        auth = auth.strip()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        # "Authorization: <token>" sem o prefixo Bearer — tolerado.
        return auth
    x_token = _get_ci(request.headers, "x-trivor-token")
    return (x_token or "").strip() or None


def autorizada(request, esperado: str) -> bool:
    """True se `request` carrega o token `esperado` (ou o modo está
    desligado). Caminhos sempre-abetos não passam aqui (o middleware
    desvia antes de checar)."""
    return token_valido(extrair_token_fornecido(request), esperado)


def caminho_sempre_aberto(path: str) -> bool:
    """True p/ os caminhos da allowlist (health/docs/assets)."""
    return path in _SEMPRE_ABERTOS


__all__ = [
    "autorizada",
    "caminho_sempre_aberto",
    "extrair_token_fornecido",
    "token_configurado",
    "token_valido",
]
