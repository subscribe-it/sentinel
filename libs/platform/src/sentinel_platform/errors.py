"""Domain exceptions mapped to RFC 7807 Problem Details."""

import logging
from http import HTTPStatus
from typing import Any, ClassVar

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

RETRY_AFTER_S = "5"


class DomainError(Exception):
    status = 400
    title = "Domain error"
    headers: ClassVar[dict[str, str]] = {}


class NotFound(DomainError):
    status = 404
    title = "Not found"


class Conflict(DomainError):
    status = 409
    title = "Conflict"


class Unauthorized(DomainError):
    status = 401
    title = "Unauthorized"
    headers: ClassVar[dict[str, str]] = {"WWW-Authenticate": "Bearer"}


class Forbidden(DomainError):
    status = 403
    title = "Forbidden"


def _problem(
    status: int,
    title: str,
    detail: str | None,
    instance: str,
    headers: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": "about:blank",
        "title": title,
        "status": status,
        "instance": instance,
    }
    if detail:
        body["detail"] = detail
    if extra:
        body.update(extra)
    return JSONResponse(
        body, status_code=status, media_type="application/problem+json", headers=headers
    )


def is_db_unavailable(exc: BaseException) -> bool:
    """True when the failure means "database unreachable / pool exhausted", not a bad query."""
    if isinstance(exc, DBAPIError):
        return exc.connection_invalidated
    return isinstance(exc, ConnectionError | PoolTimeoutError)


def error_response(path: str, exc: BaseException) -> JSONResponse:
    """Map an unexpected exception to a problem response: 503 for DB outages, else a bare 500."""
    if is_db_unavailable(exc):
        logger.error("database unavailable", exc_info=exc)
        return _problem(
            503,
            "Service Unavailable",
            None,
            path,
            {"Retry-After": RETRY_AFTER_S},
        )
    # No internals leak to clients; details go to logs/traces.
    logger.error("unhandled exception", exc_info=exc)
    return _problem(500, "Internal Server Error", None, path)


def setup_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain(request: Request, exc: DomainError) -> JSONResponse:
        return _problem(exc.status, exc.title, str(exc) or None, request.url.path, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Only loc/msg/type: "input" and "ctx" can contain the client's secrets.
        errors = [
            {"loc": list(e["loc"]), "msg": str(e["msg"]), "type": str(e["type"])}
            for e in exc.errors()
        ]
        return _problem(400, "Bad Request", None, request.url.path, extra={"errors": errors})

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        headers = dict(exc.headers) if exc.headers else None
        return _problem(
            exc.status_code, _http_title(exc.status_code), None, request.url.path, headers
        )

    @app.exception_handler(DBAPIError)
    async def _dbapi(request: Request, exc: DBAPIError) -> JSONResponse:
        return error_response(request.url.path, exc)

    @app.exception_handler(ConnectionError)
    async def _connection(request: Request, exc: ConnectionError) -> JSONResponse:
        return error_response(request.url.path, exc)

    @app.exception_handler(PoolTimeoutError)
    async def _pool_timeout(request: Request, exc: PoolTimeoutError) -> JSONResponse:
        return error_response(request.url.path, exc)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        return error_response(request.url.path, exc)


def _http_title(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return "Error"
