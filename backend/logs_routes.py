"""Rotas de logs: /api/logs, /api/logs/stats, /clear, DELETE e /cleanup.
Movidas do main.py — corpos inalterados.
"""

from fastapi import APIRouter
from logging_service import clear_logs, get_logs, get_logs_stats
from starlette.concurrency import run_in_threadpool

router = APIRouter()


@router.get("/api/logs")
async def api_get_logs(
    limit: int = 100,
    offset: int = 0,
    endpoint: str | None = None,
    error_only: bool = False,
):
    """Retorna logs paginados + stats. `limit`/`offset` são clampados:
    sem teto, `limit=1000000` puxaria a tabela inteira pra memória por call
    (o irmão /api/apply/applications já faz esse clamp)."""
    limit = max(1, min(int(limit), 1000))
    offset = max(0, int(offset))
    logs = await run_in_threadpool(
        lambda: get_logs(limit=limit, offset=offset, endpoint=endpoint, error_only=error_only)
    )
    stats = await run_in_threadpool(get_logs_stats)
    return {"logs": logs, "stats": stats}


@router.get("/api/logs/stats")
async def api_get_logs_stats_route():
    """Retorna estatísticas dos logs."""
    return await run_in_threadpool(get_logs_stats)


@router.post("/api/logs/clear")
async def api_clear_logs():
    """Limpa os logs."""
    await run_in_threadpool(clear_logs)
    return {"success": True}


@router.delete("/api/logs")
async def api_delete_logs():
    """Limpa todos os logs (fallback DELETE)."""
    await run_in_threadpool(clear_logs)
    return {"success": True}


@router.post("/api/logs/cleanup")
async def api_cleanup_logs(days: int = 90):
    """Remove logs antigos (padrão 90 dias). days < 1 vira 1:
    0/negativo apagara TODO o histórico — retenção mínima de 1 dia."""
    from logging_service import cleanup_logs

    dias = max(days, 1)
    removed = await run_in_threadpool(cleanup_logs, dias)
    return {"success": True, "removed": removed, "days": dias}
