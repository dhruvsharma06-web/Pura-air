"""Contract error shape and exception handlers."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("pura.errors")

_STATUS_CODES = {
    400: "INVALID_INPUT",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    429: "RATE_LIMITED",
    503: "UPSTREAM_UNAVAILABLE",
    500: "INTERNAL",
}


def error_body(code: str, message: str, details: list[dict[str, str]] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"code": code, "message": message}
    if details:
        body["details"] = details
    return {"error": body}


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: list[dict[str, str]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers or {}


def invalid(message: str, field: str | None = None, reason: str | None = None) -> ApiError:
    details = [{"field": field, "reason": reason or message}] if field else None
    return ApiError(400, "INVALID_INPUT", message, details)


def unauthorized(message: str = "Authentication required") -> ApiError:
    return ApiError(401, "UNAUTHORIZED", message, headers={"WWW-Authenticate": "Bearer"})


def forbidden(message: str = "Only the owner can do this") -> ApiError:
    return ApiError(403, "FORBIDDEN", message)


def not_found(message: str = "Not found") -> ApiError:
    return ApiError(404, "NOT_FOUND", message)


def conflict(message: str) -> ApiError:
    return ApiError(409, "CONFLICT", message)


def rate_limited(retry_after: int) -> ApiError:
    return ApiError(
        429, "RATE_LIMITED", "Too many requests, slow down", headers={"Retry-After": str(max(1, retry_after))}
    )


def upstream_unavailable(message: str = "A dependency is unavailable, try again shortly") -> ApiError:
    return ApiError(503, "UPSTREAM_UNAVAILABLE", message)


def _json(status: int, body: dict[str, Any], headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers=headers)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _json(exc.status, error_body(exc.code, exc.message, exc.details), exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = []
        for err in exc.errors():
            loc = [str(p) for p in err.get("loc", ()) if p not in ("body", "query", "path", "header")]
            details.append({"field": ".".join(loc) or "body", "reason": str(err.get("msg", "invalid"))[:120]})
        return _json(400, error_body("INVALID_INPUT", "The request is not valid", details[:20]))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(exc.status_code, "INVALID_INPUT" if exc.status_code < 500 else "INTERNAL")
        msg = "Not found" if exc.status_code == 404 else "Request not allowed"
        return _json(exc.status_code, error_body(code, msg), dict(exc.headers or {}))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled error", exc_info=exc)
        return _json(500, error_body("INTERNAL", "Something went wrong on our side"))
