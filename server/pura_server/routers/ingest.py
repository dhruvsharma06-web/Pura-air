from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, Request

from pura_server.deps import DeviceId, Ingest, client_ip
from pura_server.models import IngestOut, ReadingIn

router = APIRouter(tags=["ingest"])


async def _handle(device_id: str, body: ReadingIn, request: Request, svc: Ingest, key: str | None) -> dict[str, Any]:
    ip = client_ip(request)
    return await svc.ingest(device_id, key, body, ip)


@router.post(
    "/api/v1/devices/{device_id}/readings", response_model=IngestOut, response_model_exclude_none=True, status_code=202
)
async def post_reading(
    device_id: DeviceId,
    body: ReadingIn,
    request: Request,
    svc: Ingest,
    x_device_key: Annotated[str | None, Header(max_length=200)] = None,
) -> dict[str, Any]:
    return await _handle(device_id, body, request, svc, x_device_key)


@router.post(
    "/ingest/{device_id}",
    response_model=IngestOut,
    response_model_exclude_none=True,
    status_code=202,
    include_in_schema=False,
)
async def post_reading_alias(
    device_id: DeviceId,
    body: ReadingIn,
    request: Request,
    svc: Ingest,
    x_device_key: Annotated[str | None, Header(max_length=200)] = None,
) -> dict[str, Any]:
    return await _handle(device_id, body, request, svc, x_device_key)
