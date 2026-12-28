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

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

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


SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class AccessDenied(Exception):
    """An access-boundary refusal with a machine-readable code."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def in_networks(value: str, settings: Settings) -> bool:
    try:
        address = ip_address(value.strip().strip("[]"))
    except ValueError:
        return False
    return any(
        address in ip_network(network, strict=False)
        for network in settings.execution_allowed_networks
    )


def forwarded_clients(request: Request) -> list[str]:
    """Client addresses claimed by proxy headers, in any supported form.

    These headers can only narrow access: they are never used to admit a
    request, because a client can forge them. A local proxy that forwards a
    remote client (for example a Vite dev server bound to a public interface
    with ``xfwd``) therefore cannot turn that client into a loopback caller.
    """
    clients: list[str] = []
    for value in request.headers.getlist("x-forwarded-for"):
        clients += [part for part in value.split(",") if part.strip()]
    clients += request.headers.getlist("x-real-ip")
    for value in request.headers.getlist("forwarded"):
        for element in value.split(","):
            for pair in element.split(";"):
                name, _, item = pair.strip().partition("=")
                if name.lower() == "for":
                    item = item.strip('"')
                    if item.startswith("["):
                        item = item[1 : item.find("]")]
                    elif item.count(":") == 1:
                        item = item.split(":")[0]
                    clients.append(item)
    return clients


def client_allowed(request: Request) -> bool:
    settings = settings_of(request)
    host = request.client.host if request.client else None
    if host == "testclient" and settings.environment == "test":
        peer_allowed = True
    else:
        peer_allowed = in_networks(host or "", settings)
    return peer_allowed and all(
        in_networks(client, settings) for client in forwarded_clients(request)
    )


def host_allowed(request: Request) -> bool:
    """Reject foreign Host names so DNS rebinding cannot reach local data."""
    settings = settings_of(request)
    raw = (request.headers.get("host") or "").strip().lower()
    if raw.startswith("["):
        name = raw[1 : raw.find("]")]
    else:
        name = raw.rsplit(":", 1)[0] if raw.count(":") == 1 else raw
    if name == "testserver" and settings.environment == "test":
        return True
    return name in {h.lower() for h in settings.execution_allowed_hosts}


def origin_allowed(request: Request) -> bool:
    """Refuse cross-site state changes; browsers always send Origin on them.

    Body-less POSTs (cancel, archive, rerun) are CORS "simple requests" that
    skip the preflight, so CORS alone does not stop another site sending them.
    """
    if request.method in SAFE_METHODS:
        return True
    origin = request.headers.get("origin")
    if origin is None:
        return True
    return origin.rstrip("/") in {
        o.rstrip("/") for o in settings_of(request).cors_origins
    }


async def require_access(request: Request) -> None:
    """Allow configured networks or a valid execution token, on an allowed
    host and, for state changes, from no origin or an allowed origin."""
    if not host_allowed(request):
        raise AccessDenied(403, "host_not_allowed", "The request host is not allowed.")
    if not origin_allowed(request):
        raise AccessDenied(
            403, "origin_not_allowed", "Cross-site changes are not allowed."
        )
    if client_allowed(request) or token_verified(request):
        return
    if settings_of(request).execution_token is not None:
        raise AccessDenied(
            401, "token_required", "A valid execution token is required."
        )
    raise AccessDenied(403, "local_only", "Case and workflow endpoints are local-only.")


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

    @app.exception_handler(AccessDenied)
    async def access_denied(request: Request, exc: AccessDenied):
        return JSONResponse({"detail": exc.message, "code": exc.code}, exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        # Never echo submitted values: they may contain confidential evidence.
        return JSONResponse(
            {
                "detail": validation_detail(exc),
                "code": "validation_error",
            },
            422,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        detail = exc.detail if isinstance(exc.detail, str) else "Request failed."
        return JSONResponse(
            {"detail": detail, "code": STATUS_CODES.get(exc.status_code, "error")},
            exc.status_code,
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def internal(request: Request, exc: Exception):
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            {
                "detail": "An unexpected server error occurred.",
                "code": "internal_error",
            },
            500,
        )


STATUS_CODES = {
    400: "bad_request",
    401: "unauthorised",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "too_large",
    422: "validation_error",
    429: "capacity_exceeded",
    503: "unavailable",
}


def validation_detail(exc: ValidationError | RequestValidationError) -> list[dict]:
    """Validation errors without echoing submitted input values.

    Pydantic messages can quote the offending value (for example literal
    errors), so only messages for value-free error types are passed through.
    """
    return [
        {
            "loc": [str(part) for part in error["loc"]],
            "msg": error["msg"] if error["type"] in VALUE_FREE else "Invalid value.",
            "type": error["type"],
        }
        for error in exc.errors()
    ]


VALUE_FREE = frozenset(
    {
        "missing",
        "extra_forbidden",
        "string_too_short",
        "string_too_long",
        "too_short",
        "too_long",
        "greater_than",
        "greater_than_equal",
        "less_than",
        "less_than_equal",
        "int_type",
        "int_parsing",
        "float_type",
        "float_parsing",
        "bool_type",
        "bool_parsing",
        "string_type",
        "list_type",
        "dict_type",
        "model_type",
        "uuid_parsing",
        "uuid_type",
        "date_parsing",
        "date_from_datetime_parsing",
        "datetime_parsing",
        "datetime_from_date_parsing",
        "json_invalid",
        "literal_error",
        "enum",
        "string_pattern_mismatch",
        "url_parsing",
        "url_scheme",
        "value_error",
    }
)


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
