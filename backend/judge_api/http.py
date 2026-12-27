"""Shared HTTP concerns: access boundary, body limits and error mapping.

The access boundary is deliberately minimal and suitable only for a local or
explicitly trusted research deployment: case and run endpoints accept
clients from the configured networks (loopback by default) or callers that
present the server execution token. It is not user authentication.
"""

import hmac
import json
import logging
from ipaddress import ip_address, ip_network
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from judge_api.cases.revisions import RevisionRejected
from judge_api.persistence.store import (
    CapacityExceeded,
    Conflict,
    NotFound,
    Store,
    Unavailable,
)
from judge_api.runs.config import ExecutionDenied
from judge_api.settings import Settings

logger = logging.getLogger(__name__)
TOKEN_HEADER = "X-Judge-Execution-Token"


def settings_of(request: Request) -> Settings:
    return request.app.state.settings


def token_verified(request: Request) -> bool:
    token = settings_of(request).execution_token
    supplied = request.headers.get(TOKEN_HEADER)
    if token is None or not supplied:
        return False
    return hmac.compare_digest(
        supplied.encode("utf-8"), token.get_secret_value().encode("utf-8")
    )


def client_allowed(request: Request) -> bool:
    settings = settings_of(request)
    host = request.client.host if request.client else None
    if host == "testclient" and settings.environment == "test":
        return True
    try:
        address = ip_address(host or "")
    except ValueError:
        return False
    return any(
        address in ip_network(network, strict=False)
        for network in settings.execution_allowed_networks
    )


async def require_access(request: Request) -> None:
    """Allow configured networks or a valid execution token."""
    if client_allowed(request) or token_verified(request):
        return
    if settings_of(request).execution_token is not None:
        raise HTTPException(401, "A valid execution token is required.")
    raise HTTPException(403, "Case and workflow endpoints are local-only.")


def get_store(request: Request) -> Store:
    return request.app.state.store


StoreDep = Annotated[Store, Depends(get_store)]


def page_limit(request: Request, limit: int) -> int:
    return min(limit, settings_of(request).api_page_limit)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(NotFound)
    async def not_found(request: Request, exc: NotFound):
        return JSONResponse({"detail": str(exc), "code": "not_found"}, 404)

    @app.exception_handler(Conflict)
    async def conflict(request: Request, exc: Conflict):
        return JSONResponse(
            {"detail": exc.message, "code": exc.code, "context": exc.detail}, 409
        )

    @app.exception_handler(CapacityExceeded)
    async def capacity(request: Request, exc: CapacityExceeded):
        return JSONResponse(
            {"detail": str(exc), "code": "capacity_exceeded"},
            429,
            headers={"Retry-After": "30"},
        )

    @app.exception_handler(Unavailable)
    async def unavailable(request: Request, exc: Unavailable):
        return JSONResponse(
            {"detail": "The case database is unavailable.", "code": "unavailable"}, 503
        )

    @app.exception_handler(ExecutionDenied)
    async def denied(request: Request, exc: ExecutionDenied):
        return JSONResponse(
            {"detail": exc.message, "code": "execution_denied"}, exc.status
        )

    @app.exception_handler(RevisionRejected)
    async def rejected(request: Request, exc: RevisionRejected):
        return JSONResponse({"detail": str(exc), "code": "revision_rejected"}, 422)


def validation_detail(exc: ValidationError) -> list[dict]:
    """Validation errors without echoing submitted input values."""
    return [
        {"loc": list(error["loc"]), "msg": error["msg"], "type": error["type"]}
        for error in exc.errors()
    ]


class BodyTooLarge(Exception):
    pass


class BodyLimitMiddleware:
    """Reject request bodies above ``max_bytes`` before they are parsed."""

    def __init__(self, app, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    too_large = int(value) > self.max_bytes
                except ValueError:
                    too_large = True
                if too_large:
                    return await self.reject(send)
        received = 0
        started = False

        async def limited():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise BodyTooLarge
            return message

        async def tracking(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited, tracking)
        except BodyTooLarge:
            if not started:
                await self.reject(send)

    async def reject(self, send) -> None:
        body = json.dumps(
            {"detail": "The request body is too large.", "code": "too_large"}
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
