"""Rotas de IA genérica: /api/test-connection (ping do provedor) e
/api/ia/analyze. Movidas do main.py — corpos inalterados.
"""

import time

import httpx
from app_log import get_app_logger
from fastapi import APIRouter, Form, HTTPException, Request
from llm_core import _resolve_key_and_client
from openai import OpenAI
from rate_limit import limiter
from starlette.concurrency import run_in_threadpool

logger = get_app_logger(__name__)
router = APIRouter()


@router.post("/api/test-connection")
@limiter.limit("10/minute")
async def api_test_ia_connection(
    request: Request,
    api_key: str = Form(...),
    api_url: str = Form(""),
    model_name: str = Form(""),
    text: str = Form(""),
):
    """Ping de conexão do provedor de IA com custo mínimo: 1 chamada,
    1 token de saída. `text` não é usado de propósito (o prompt do ping
    é fixo e pequeno, independente do que o front envie)."""
    key = (api_key or "").strip()
    if not key:
        raise HTTPException(status_code=400, detail="Chave de API não fornecida.")
    base_url = (api_url or "").strip() or "https://api.openai.com/v1"
    model = (model_name or "").strip() or "gpt-4o"
    start = time.time()
    try:
        client = OpenAI(api_key=key, base_url=base_url, timeout=httpx.Timeout(20, connect=10.0))
        response = await run_in_threadpool(
            client.chat.completions.create,
            model=model,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=1,
        )
        usage = response.usage
        return {
            "success": True,
            "message": f"Conexão OK ({model})",
            "model": model,
            "latency_ms": round((time.time() - start) * 1000),
            "usage": {
                "prompt_tokens": usage.prompt_tokens if usage else 0,
                "completion_tokens": usage.completion_tokens if usage else 0,
            },
        }
    except Exception as e:
        # Sanitiza: a chave nunca deve aparecer na resposta nem no log.
        detail = str(e).replace(key, "")[:300]
        raise HTTPException(status_code=502, detail=f"Erro na conexão: {detail}")


@router.post("/api/ia/analyze")
@limiter.limit("20/minute")
async def analyze_ia(
    request: Request,
    api_key: str = Form(None),
    api_url: str = Form(None),
    model_name: str = Form(None),
    provider_id: str = Form(None),
    content: str = Form(...),
    filename: str = Form(None),
):
    # Mesma cadeia dos demais endpoints LLM — antes, provider_id era
    # aceito e SILENCIOSAMENTE ignorado aqui (só api_key/env/provider salvo),
    # o que deixava este contrato inconsistente com /api/cv/* e /api/linkedin/*.
    client, key, selected_model, _base_url = _resolve_key_and_client(
        provider_id, api_key, api_url, model_name
    )
    if client is None:
        raise HTTPException(status_code=400, detail="Chave de API não fornecida.")

    try:
        response = await run_in_threadpool(
            client.chat.completions.create,
            model=selected_model,
            messages=[
                {
                    "role": "system",
                    "content": "Você é um especialista em análise de currículos e mercado de trabalho.",
                },
                {"role": "user", "content": content},
            ],
            temperature=0.7,
            max_tokens=2000,
        )
        return {
            "success": True,
            "result": response.choices[0].message.content,
            "model": selected_model,
            "usage": {
                "prompt_tokens": response.usage.prompt_tokens if response.usage else 0,
                "completion_tokens": response.usage.completion_tokens if response.usage else 0,
            },
        }
    except Exception:
        # Detalhe/stacktrace vão só para os logs — o cliente recebe mensagem estática
        logger.exception("[IA] Erro na análise de IA")
        raise HTTPException(status_code=500, detail="Erro na análise de IA. Tente novamente.")
