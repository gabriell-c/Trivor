"""Infraestrutura LLM compartilhada pelas rotas de domínio: caminhos de
arquivos de prompt, resolução de chave/provider (provider_id → TRIVOR_IAS →
OPENAI_API_KEY → provider salvo), parse da resposta JSON da LLM e
construção do client.

Separada do main.py para as rotas importarem sem ciclo (um router nunca
importa main; main importa os routers). O main.py mantém uma facade para os
nomes históricos (testes fazem `from main import _get_provider_for_tool`
e similares).
"""

import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import httpx
from app_log import get_app_logger
from fastapi import HTTPException
from openai import OpenAI

logger = get_app_logger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
KNOWLEDGE_DIR = BASE_DIR / "knowledge"
LINKEDIN_PROMPT_FILE = KNOWLEDGE_DIR / "linkedin_prompt.md"
CV_FIT_PROMPT_FILE = KNOWLEDGE_DIR / "cv_fit_prompt.md"
RECRUITER_PROMPT_FILE = KNOWLEDGE_DIR / "recruiter_prompt.md"
COVER_LETTER_PROMPT_FILE = KNOWLEDGE_DIR / "cover_letter_prompt.md"
CV_DIFF_PROMPT_FILE = KNOWLEDGE_DIR / "cv_diff_prompt.md"

# Timeout global das chamadas LLM: 120s no total (gerações longas), 10s para
# abrir a conexão — sem timeout, uma base_url morta pendura o request por um tempo indeterminado.
_LLM_TIMEOUT = httpx.Timeout(120, connect=10.0)


def _mask_key_preview(key: str) -> str:
    """Preview da chave para logs: apenas o SUFIXO (últimos 4 chars).
    O prefixo nunca vai para o banco de logs (retention 90d)."""
    if not key or len(key) <= 4:
        return "***"
    return f"…{key[-4:]}"


def _find_provider_by_id(provider_id: str | None):
    """Localiza um provider por id em TRIVOR_IAS (ou None se ausente/inválido).
    Sem 'any provider' — a escolha explícita do usuário tem que bater em algo
    concreto, senão a rota levanta 404 (veja _resolve_key_and_client)."""
    if not provider_id:
        return None
    try:
        providers = json.loads(os.environ.get("TRIVOR_IAS", "[]"))
        return next((p for p in providers if p.get("id") == provider_id), None)
    except Exception:
        return None


def _get_provider_for_tool(tool: str):
    """Retorna o melhor provider para uma ferramenta, ou None.
    Considera apenas usedFor em ('all', tool) — um provider dedicado a OUTRA
    ferramenta nunca entra como fallback (o fallback 'qualquer um com apiKey'
    antes ignorava usedFor e podia usar, p.ex., a chave de 'market' para o
    currículo)."""
    try:
        providers = json.loads(os.environ.get("TRIVOR_IAS", "[]"))
        if not providers:
            return None
        # Prioridade: all > tool-specific
        for priority in ("all", tool):
            for p in providers:
                if p.get("usedFor") == priority and p.get("apiKey"):
                    return p
        return None
    except Exception:
        return None


def _parse_llm_json(result_text: str) -> dict:
    """Faz parse da resposta JSON da LLM (response_format json_object).
    Se a resposta vier com markdown/lixo, tenta extrair o primeiro {...};
    se tudo falhar, devolve um dict mínimo com o texto bruto (o endpoint decide)."""
    text = (result_text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        if text.endswith("```"):
            text = text.rsplit("```", 1)[0].strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {"raw": result_text}
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            try:
                data = json.loads(match.group())
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                pass
        return {"raw": result_text, "error": "Não foi possível parsear JSON"}


# Fallbacks de endpoints LLM quando model/base_url não vêm da requisição
# (omniroute local na porta 20128)
_LLM_FALLBACK_MODEL = "auto/best-coding"
_LLM_FALLBACK_BASE_URL = "http://localhost:20128/v1"


# ── Seam ÚNICO de credenciais LLM (F1 do roadmap de refator) ──────────────
# Antes havia 4 cópias desta cadeia (llm_core, cv_helpers, market_routes,
# linkedin_routes) com semânticas divergentes. Agora o `tool` nomeia as
# tabelas abaixo — mudar uma regra (novo usedFor, novo fallback) é editar 1
# lugar, e os 5 endpoints CV + market + linkedin + ia mudam junto.

# Provider DEDICADO a outra ferramenta nunca é usado implicitamente:
# usedFor em `_BLOCKED_USED_FOR[tool]` não entra na cadeia de `tool`.
_BLOCKED_USED_FOR: dict[str, tuple[str, ...]] = {
    "curriculo": ("none", "market"),
    "linkedin": ("none", "market"),
    "market": ("none", "curriculo", "linkedin"),
}
# Qual pool de providers salvos é o fallback de cada tool (um provider
# dedicado a 'curriculo' é fallback do LinkedIn, mas NUNCA do mercado).
_FALLBACK_TOOL: dict[str, str] = {
    "curriculo": "curriculo",
    "linkedin": "curriculo",
    "market": "market",
}


@dataclass(frozen=True)
class LLMCredentials:
    """Resultado de resolve_llm_credentials — SEM client: quem consome
    constrói o OpenAI no próprio namespace (preserva os patch targets
    cv_helpers.OpenAI / llm_core.OpenAI que os testes usam)."""

    key: str
    base_url: str
    model: str


def resolve_llm_credentials(
    tool: str,
    provider_id: str | None = None,
    form_key: str | None = None,
    form_url: str | None = None,
    form_model: str | None = None,
    strict: bool = False,
) -> LLMCredentials | None:
    """Cadeia ÚNICA de credenciais: provider_id (escolha explícita da UI) →
    chave do form → OPENAI_API_KEY (env) → provider salvo do pool de `tool`.

    strict=True (rotas CV): provider_id ausente em TRIVOR_IAS → 404;
    encontrado mas desabilitado/sem chave → 400 (a escolha explícita NUNCA
    é redirecionada silenciosamente). strict=False (market/linkedin,
    legado documentado): problema no provider_id cai no próximo elo.
    None quando nenhum elo tem chave.

    Deliberadamente NÃO aplica default de model/base_url: isso é decisão de
    produto por tool (CV cai no router local; market/linkedin caem na
    OpenAI oficial). O consumidor aplica o seu default nos campos vazios."""
    key, url, model = form_key, form_url, form_model
    blocked = _BLOCKED_USED_FOR.get(tool, ("none",))
    if provider_id:
        prov = _find_provider_by_id(provider_id)
        if prov is not None and prov.get("usedFor") not in blocked and prov.get("apiKey"):
            key = prov["apiKey"]
            url = prov.get("apiUrl") or url
            model = prov.get("modelName") or model
        elif strict:
            if prov is None:
                raise HTTPException(status_code=404, detail="Provider não encontrado.")
            if prov.get("usedFor") in blocked:
                raise HTTPException(
                    status_code=400,
                    detail="Este provider não está habilitado para esta ferramenta.",
                )
            raise HTTPException(
                status_code=400,
                detail="O provider selecionado não tem chave de API configurada.",
            )
        else:
            logger.warning(
                f"[LLM] provider_id={provider_id} não resolveu para '{tool}' "
                "(ausente/desabilitado/sem chave); seguindo a cadeia de fallback."
            )
    if not key or key.strip() == "":
        key = os.getenv("OPENAI_API_KEY", "")
    if not key or key.strip() == "":
        prov = _get_provider_for_tool(_FALLBACK_TOOL.get(tool, tool))
        if prov:
            key = prov["apiKey"]
            url = prov.get("apiUrl") or url
            model = prov.get("modelName") or model
    if not key or key.strip() == "":
        return None
    return LLMCredentials(
        key=key.strip(), base_url=(url or "").strip(), model=(model or "").strip()
    )


# Cache de prompt files por mtime — um dev edita knowledge/*.md raramente;
# cada request NÃO deve re-abrir e re-lê os 5 arquivos de disco. O mtime
# invalida, então a edição continua valendo no próximo request.
_PROMPT_CACHE: dict = {}  # {Path: (mtime_ns, texto)}
_PROMPT_CACHE_LOCK = threading.Lock()


def ler_prompt(caminho, default: str) -> str:
    """Lê um prompt de knowledge/ com cache por mtime.

    Antes cada request re-abria e re-leu o arquivo do disco (5 prompts por
    análise de CV — I/O por request, sem motivo: os arquivos só mudam quando
    o dev edita). O cache invalida quando o mtime muda — editar o prompt
    continua valendo no próximo request. Arquivo ausente → default embutido
    (comportamento anterior preservado)."""
    try:
        st = caminho.stat()
    except OSError:
        return default
    with _PROMPT_CACHE_LOCK:
        cached = _PROMPT_CACHE.get(caminho)
        if cached and cached[0] == st.st_mtime_ns:
            return cached[1]
    with open(caminho, encoding="utf-8") as f:
        texto = f.read()
    with _PROMPT_CACHE_LOCK:
        _PROMPT_CACHE[caminho] = (st.st_mtime_ns, texto)
    return texto


def _resolve_key_and_client(
    provider_id: str | None, api_key: str | None, api_url: str | None, model_name: str | None
):
    """Resolve as credenciais LLM na ordem:
    provider_id (via TRIVOR_IAS no ambiente) → api_key fornecida →
    OPENAI_API_KEY → provider salvo de 'curriculo' (_get_provider_for_tool).

    Retorna (client, key, model, base_url). Sem chave em nenhum nível,
    client vem None — o endpoint levanta 400. provider_id inexistente
    levanta 404 na hora (não pode silenciosamente virar outra chave).
    Implementação delega para a seam única resolve_llm_credentials (F1);
    o default de model/base do CV (router local) é aplicado aqui, não no
    core — market/linkedin usam defaults diferentes."""
    resolved = resolve_llm_credentials(
        "curriculo", provider_id, api_key, api_url, model_name, strict=True
    )
    if resolved is None:
        return None, None, None, None
    base_url = (
        resolved.base_url or os.getenv("OPENAI_BASE_URL", "").strip() or _LLM_FALLBACK_BASE_URL
    )
    selected_model = resolved.model or _LLM_FALLBACK_MODEL
    client = OpenAI(api_key=resolved.key, base_url=base_url, timeout=_LLM_TIMEOUT)
    return client, resolved.key, selected_model, base_url
