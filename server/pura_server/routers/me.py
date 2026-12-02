from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from pura_server.deps import CurrentUser, Devices, Events, services
from pura_server.models import AlertsModel, EventsOut, PushTokenDeleteIn, PushTokenIn
from pura_server.services.container import Services

router = APIRouter(prefix="/api/v1/me", tags=["me"])


@router.get("/alerts", response_model=AlertsModel)
async def get_alerts(user: CurrentUser, events: Events) -> dict[str, Any]:
    return await events.prefs(user.uid)


@router.put("/alerts", response_model=AlertsModel)
async def put_alerts(
    body: AlertsModel, user: CurrentUser, svc: Annotated[Services, Depends(services)]
) -> dict[str, Any]:
    prefs = body.model_dump()
    await svc.io(svc.store.set_alert_prefs, user.uid, prefs)
    return prefs


@router.get("/events", response_model=EventsOut)
async def get_events(
    user: CurrentUser, devices: Devices, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> dict[str, Any]:
    return {"events": await devices.get_events(user.uid, limit)}


MAX_TOKENS = 10


@router.put("/push-token", status_code=204)
async def put_push_token(body: PushTokenIn, user: CurrentUser, svc: Annotated[Services, Depends(services)]) -> Response:
    tokens = [t for t in await svc.io(svc.store.get_push_tokens, user.uid) if t != body.token]
    tokens.append(body.token)
    await svc.io(svc.store.set_push_tokens, user.uid, tokens[-MAX_TOKENS:])
    return Response(status_code=204)


@router.delete("/push-token", status_code=204)
async def delete_push_token(
    user: CurrentUser, svc: Annotated[Services, Depends(services)], body: PushTokenDeleteIn | None = None
) -> Response:
    """Without a body every token of the caller is removed (sign-out)."""
    if body is not None and body.token:
        tokens = [t for t in await svc.io(svc.store.get_push_tokens, user.uid) if t != body.token]
    else:
        tokens = []
    await svc.io(svc.store.set_push_tokens, user.uid, tokens)
    return Response(status_code=204)
