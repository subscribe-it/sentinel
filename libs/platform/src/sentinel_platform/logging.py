"""JSON logs with request_id / tenant_id via ContextVars, plus request-id middleware."""

import logging
import re
import sys
import uuid

from pythonjsonlogger.json import JsonFormatter
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from sentinel_platform.context import request_id_var, tenant_id_var, user_id_var
from sentinel_platform.settings import ServiceSettings

_HANDLER_MARK = "_sentinel_handler"
_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_REQUEST_ID_HEADER = "X-Request-ID"


class _ContextFilter(logging.Filter):
    def __init__(self, service: str) -> None:
        super().__init__()
        self._service = service

    def filter(self, record: logging.LogRecord) -> bool:
        record.service = self._service
        record.request_id = request_id_var.get()
        record.tenant_id = tenant_id_var.get()
        record.user_id = user_id_var.get()
        return True


def configure_logging(settings: ServiceSettings) -> None:
    """Configure the root logger; safe to call repeatedly."""
    root = logging.getLogger()
    root.setLevel(settings.LOG_LEVEL.upper())
    for existing in [h for h in root.handlers if getattr(h, _HANDLER_MARK, False)]:
        root.removeHandler(existing)

    handler = logging.StreamHandler(sys.stderr)
    setattr(handler, _HANDLER_MARK, True)
    handler.addFilter(_ContextFilter(settings.SERVICE_NAME))
    formatter: logging.Formatter
    if settings.JSON_LOG:
        formatter = JsonFormatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s "
            "%(service)s %(request_id)s %(tenant_id)s %(user_id)s"
        )
    else:
        formatter = logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"
        )
    handler.setFormatter(formatter)
    root.addHandler(handler)


class RequestContextMiddleware:
    """Pure ASGI middleware: sets request_id_var and echoes X-Request-ID."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex
        for name, value in scope["headers"]:
            if name == b"x-request-id":
                candidate = value.decode("latin-1")
                if _REQUEST_ID_RE.fullmatch(candidate):
                    request_id = candidate
                break

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[_REQUEST_ID_HEADER] = request_id
            await send(message)

        token = request_id_var.set(request_id)
        try:
            await self.app(scope, receive, send_with_id)
        finally:
            request_id_var.reset(token)
