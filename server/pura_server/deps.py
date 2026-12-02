"""FastAPI dependencies."""

from __future__ import annotations

import ipaddress
from typing import Annotated, Any

from fastapi import Depends, Path, Request

from pura_server.auth import TokenVerifier, User
from pura_server.errors import ApiError, rate_limited, unauthorized
from pura_server.models import DEVICE_ID_PATTERN
from pura_server.services.container import Services
from pura_server.services.devices import DeviceService
from pura_server.services.events import EventService
from pura_server.services.ingest import IngestService

DeviceId = Annotated[str, Path(pattern=DEVICE_ID_PATTERN)]


def services(request: Request) -> Services:
    svc: Services = request.app.state.svc
    return svc


def device_service(request: Request) -> DeviceService:
    s: DeviceService = request.app.state.device_service
    return s


def event_service(request: Request) -> EventService:
    s: EventService = request.app.state.event_service
    return s


def ingest_service(request: Request) -> IngestService:
    s: IngestService = request.app.state.ingest_service
    return s


def _trusted(addr: str, nets: list[Any]) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return any(ip in n for n in nets)


def client_ip(request: Request) -> str:
    """Peer address. X-Forwarded-For is only honoured when the peer is in TRUSTED_PROXIES
    (rightmost entry that is not itself a trusted proxy)."""
    peer = request.client.host if request.client else "unknown"
    nets = services(request).settings.trusted_proxy_networks
    if not nets or not _trusted(peer, nets):
        return peer
    chain = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    for hop in reversed(chain):
        if not _trusted(hop, nets):
            return hop
    return peer


async def current_user(request: Request) -> User:
    svc0 = services(request)
    ip = client_ip(request)
    fail_key = f"auth-fail:{ip}"
    if svc0.limiter.available(fail_key, svc0.limits.auth_fail_per_min) < 1:
        raise rate_limited(10)
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        svc0.limiter.take(fail_key, svc0.limits.auth_fail_per_min)
        raise unauthorized("Invalid or missing credentials")
    verifier: TokenVerifier = request.app.state.verifier
    try:
        user = await verifier.verify(token.strip())
    except ApiError as exc:
        if exc.status == 401:
            svc0.limiter.take(fail_key, svc0.limits.auth_fail_per_min)
        raise
    svc = services(request)
    allowed, retry = svc.limiter.take(f"user:{user.uid}", svc.limits.user_per_min)
    if not allowed:
        raise rate_limited(retry)
    request.state.uid = user.uid
    return user


def claim_limit(request: Request, user: Annotated[User, Depends(current_user)]) -> User:
    """Claim and join share one 5/min/user bucket (on top of the general limit)."""
    svc = services(request)
    allowed, retry = svc.limiter.take(f"claim:{user.uid}", svc.limits.claim_per_min)
    if not allowed:
        raise rate_limited(retry)
    return user


ClientIp = Annotated[str, Depends(client_ip)]
CurrentUser = Annotated[User, Depends(current_user)]
ClaimUser = Annotated[User, Depends(claim_limit)]
Devices = Annotated[DeviceService, Depends(device_service)]
Events = Annotated[EventService, Depends(event_service)]
Ingest = Annotated[IngestService, Depends(ingest_service)]
