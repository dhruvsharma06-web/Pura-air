from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from pura_server.errors import upstream_unavailable

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, bool]:
    return {"ok": True}


@router.get("/ready")
async def ready(request: Request) -> dict[str, Any]:
    svc = request.app.state.svc
    try:
        await svc.io(svc.store.ping)
    except Exception as exc:
        raise upstream_unavailable("Store is unavailable") from exc
    return {"ok": True, "store": svc.store.name, "models": svc.ai.versions()}
