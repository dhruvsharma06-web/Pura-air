"""Application factory."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from pura_server import __version__
from pura_server.auth import FirebaseTokenVerifier, LocalTokenVerifier, TokenVerifier
from pura_server.errors import register_error_handlers
from pura_server.logging_setup import configure_logging
from pura_server.middleware import PuraMiddleware
from pura_server.ratelimit import Limits, TokenBucketLimiter
from pura_server.routers import devices, health, ingest, me
from pura_server.security import hash_secret
from pura_server.services.ai import AiEngine, AiService, MockAiEngine, PuraAiEngine
from pura_server.services.bridge_base import DeviceBridge, NullBridge
from pura_server.services.container import Services
from pura_server.services.devices import DeviceService
from pura_server.services.events import EventService
from pura_server.services.ingest import IngestService
from pura_server.services.maintenance import start_jobs
from pura_server.services.notifier import FcmNotifier, LogNotifier, Notifier
from pura_server.services.rtdb_bridge import FirebaseRtdb, RtdbBridge
from pura_server.settings import Settings
from pura_server.store.base import Store
from pura_server.timeutil import Clock, utcnow

log = logging.getLogger("pura.main")


def build_store(settings: Settings) -> Store:
    if settings.store == "sqlite":
        from pura_server.store.sqlite import SqliteStore

        return SqliteStore(settings.sqlite_path)
    from pura_server.store.hybrid import HybridStore
    from pura_server.store.sqlite import SqliteStore

    # A separate file, so local dev data and cloud devices never mix.
    return HybridStore(_firestore_store(settings), SqliteStore(settings.sqlite_path + ".telemetry"))


def init_firebase(settings: Settings) -> None:
    """Start the Firebase Admin SDK once (Firestore and/or the Realtime Database bridge)."""
    import firebase_admin
    from firebase_admin import credentials

    if not firebase_admin._apps:
        cred = (
            credentials.Certificate(settings.firebase_credentials_path)
            if settings.firebase_credentials_path
            else credentials.ApplicationDefault()
        )
        opts = {"databaseURL": settings.firebase_database_url} if settings.firebase_database_url else None
        firebase_admin.initialize_app(cred, opts)


def _firestore_store(settings: Settings) -> Store:
    from firebase_admin import firestore

    from pura_server.store.firestore import FirestoreStore

    init_firebase(settings)
    return FirestoreStore(firestore.client())


def build_engine(settings: Settings) -> AiEngine | None:
    if settings.use_mock_ai:
        return MockAiEngine()
    try:
        return PuraAiEngine(settings.models_dir)
    except Exception as exc:  # the AI is optional for ingest: readings must never be lost
        log.error("ai engine not loaded; forecast and cause will be null", extra={"error": type(exc).__name__})
        return None


def create_app(
    settings: Settings | None = None,
    *,
    store: Store | None = None,
    engine: AiEngine | None = None,
    notifier: Notifier | None = None,
    verifier: TokenVerifier | None = None,
    bridge: DeviceBridge | None = None,
    clock: Clock = utcnow,
    limits: Limits | None = None,
    limiter: TokenBucketLimiter | None = None,
    start_background: bool = True,
    use_engine_arg: bool = False,
) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level)

    store = store or build_store(settings)
    if engine is None and not use_engine_arg:
        engine = build_engine(settings)
    pepper = (
        settings.server_pepper.get_secret_value().encode() if settings.server_pepper else store.get_or_create_pepper()
    )
    if notifier is None:
        notifier = FcmNotifier(store) if settings.store == "firestore" else LogNotifier()
    if verifier is None:
        verifier = LocalTokenVerifier(settings.local_users()) if settings.store == "sqlite" else FirebaseTokenVerifier()

    svc = Services(
        settings=settings,
        store=store,
        ai=AiService(engine, settings.ai_timeout_s),
        notifier=notifier,
        clock=clock,
        pepper=pepper,
        dummy_hash=hash_secret(pepper, "dummy-secret-for-constant-time"),
        limiter=limiter or TokenBucketLimiter(),
        limits=limits or Limits(),
    )
    events = EventService(svc)
    ingest_service = IngestService(svc, events)
    if bridge is None:
        # The hardware bridge runs whenever a Realtime Database is configured. In sqlite mode this lets a
        # local server drive a real device: only devices/{id}/controls and /forecast are written to Firebase.
        if settings.firebase_database_url:
            init_firebase(settings)
            bridge = RtdbBridge(svc, ingest_service, FirebaseRtdb())
        else:
            bridge = NullBridge()
    svc.bridge = bridge

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        tasks = start_jobs(svc, events) if start_background else []
        try:
            yield
        finally:
            for t in tasks:
                t.cancel()
            await svc.drain()
            try:
                await svc.bridge.close()
            except Exception as exc:  # never block shutdown
                log.warning("bridge close failed", extra={"error": type(exc).__name__})
            svc.ai.shutdown()

    app = FastAPI(
        title="Pura Air API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.enable_docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.enable_docs else None,
    )
    app.state.svc = svc
    app.state.verifier = verifier
    app.state.event_service = events
    app.state.device_service = DeviceService(svc)
    app.state.ingest_service = ingest_service

    register_error_handlers(app)
    for r in (health.router, ingest.router, devices.router, me.router):
        app.include_router(r)

    app.add_middleware(PuraMiddleware)
    origins = settings.cors_origin_list
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Request-Id"],
            expose_headers=["X-Request-Id", "Retry-After"],
            max_age=600,
        )
    return app


def app_factory() -> Any:
    """uvicorn --factory pura_server.main:app_factory"""
    return create_app()
