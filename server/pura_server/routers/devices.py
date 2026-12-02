from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Response

from pura_server.deps import ClaimUser, ClientIp, CurrentUser, DeviceId, Devices
from pura_server.errors import invalid
from pura_server.models import (
    ClaimIn,
    ControlsIn,
    ControlsOut,
    DevicePatchIn,
    DevicesOut,
    HistoryOut,
    JoinIn,
    MembersOut,
    ShareOut,
    SnapshotOut,
)

router = APIRouter(prefix="/api/v1/devices", tags=["devices"])


@router.get("", response_model=DevicesOut)
async def list_devices(user: CurrentUser, svc: Devices) -> dict[str, Any]:
    return {"devices": await svc.list_all(user.uid)}


# Static paths before /{device_id} so "claim" and "join" are never read as ids.
@router.post("/claim", response_model=SnapshotOut, status_code=201)
async def claim(body: ClaimIn, user: ClaimUser, svc: Devices, ip: ClientIp) -> dict[str, Any]:
    return await svc.claim(user.uid, body, ip)


@router.post("/join", response_model=SnapshotOut, status_code=201)
async def join(body: JoinIn, user: ClaimUser, svc: Devices, ip: ClientIp) -> dict[str, Any]:
    return await svc.join(user.uid, body.code, ip)


@router.get("/{device_id}", response_model=SnapshotOut)
async def get_device(device_id: DeviceId, user: CurrentUser, svc: Devices) -> dict[str, Any]:
    return await svc.get(user.uid, device_id)


@router.patch("/{device_id}", response_model=SnapshotOut)
async def patch_device(device_id: DeviceId, body: DevicePatchIn, user: CurrentUser, svc: Devices) -> dict[str, Any]:
    return await svc.patch(user.uid, device_id, body)


@router.delete("/{device_id}", status_code=204)
async def delete_device(device_id: DeviceId, user: CurrentUser, svc: Devices) -> Response:
    await svc.delete(user.uid, device_id)
    return Response(status_code=204)


@router.get("/{device_id}/history", response_model=HistoryOut)
async def history(
    device_id: DeviceId,
    user: CurrentUser,
    svc: Devices,
    range: Annotated[str, Query()] = "24h",  # noqa: A002 - name fixed by contract
) -> dict[str, Any]:
    if range not in ("1h", "24h", "7d"):
        raise invalid("range must be 1h, 24h or 7d", "range", "must be 1h, 24h or 7d")
    return await svc.history(user.uid, device_id, range)


@router.put("/{device_id}/controls", response_model=ControlsOut)
async def put_controls(device_id: DeviceId, body: ControlsIn, user: CurrentUser, svc: Devices) -> dict[str, Any]:
    return await svc.set_controls(user.uid, device_id, body)


@router.post("/{device_id}/share", response_model=ShareOut, status_code=201)
async def share(device_id: DeviceId, user: CurrentUser, svc: Devices) -> dict[str, Any]:
    return await svc.share(user.uid, device_id)


@router.get("/{device_id}/members", response_model=MembersOut)
async def members(device_id: DeviceId, user: CurrentUser, svc: Devices) -> dict[str, Any]:
    return {"members": await svc.members(user.uid, device_id)}


@router.delete("/{device_id}/members/{uid}", status_code=204)
async def remove_member(
    device_id: DeviceId, uid: Annotated[str, Path(min_length=1, max_length=128)], user: CurrentUser, svc: Devices
) -> Response:
    await svc.remove_member(user.uid, device_id, uid)
    return Response(status_code=204)
