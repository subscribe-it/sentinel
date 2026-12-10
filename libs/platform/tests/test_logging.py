import asyncio
import io
import json
import logging
from collections.abc import Iterator

import httpx
import pytest
from fastapi import FastAPI

from sentinel_platform.context import request_id_var
from sentinel_platform.logging import RequestContextMiddleware, configure_logging
from sentinel_platform.settings import ServiceSettings


@pytest.fixture
def log_stream() -> Iterator[io.StringIO]:
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    configure_logging(ServiceSettings(SERVICE_NAME="testsvc"))
    stream = io.StringIO()
    for handler in root.handlers:
        if getattr(handler, "_sentinel_handler", False) and isinstance(
            handler, logging.StreamHandler
        ):
            handler.setStream(stream)
    yield stream
    root.handlers[:] = saved_handlers
    root.setLevel(saved_level)


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)

    @app.get("/id")
    async def read_id() -> dict[str, str | None]:
        logging.getLogger("t").info("inside request")
        await asyncio.sleep(0.01)
        return {"id": request_id_var.get()}

    return app


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=_app()), base_url="http://t")


async def test_generates_request_id() -> None:
    async with _client() as client:
        response = await client.get("/id")
    header = response.headers["X-Request-ID"]
    assert len(header) == 32
    assert response.json() == {"id": header}
    assert request_id_var.get() is None


async def test_echoes_valid_id() -> None:
    async with _client() as client:
        response = await client.get("/id", headers={"X-Request-ID": "abc-123.x_y"})
    assert response.headers["X-Request-ID"] == "abc-123.x_y"


@pytest.mark.parametrize("bad", ["a" * 200, "bad id", "semi;colon"])
async def test_replaces_invalid_id(bad: str) -> None:
    async with _client() as client:
        response = await client.get("/id", headers={"X-Request-ID": bad})
    assert response.headers["X-Request-ID"] != bad
    assert len(response.headers["X-Request-ID"]) == 32


async def test_replaces_id_with_newline() -> None:
    # httpx rejects raw newlines client-side, so drive the ASGI app directly.
    sent: list[dict[str, object]] = []

    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/id",
        "query_string": b"",
        "scheme": "http",
        "server": ("t", 80),
        "client": ("c", 1),
        "root_path": "",
        "http_version": "1.1",
        "headers": [(b"x-request-id", b"abc\nINJECT")],
    }
    await _app()(scope, receive, send)  # type: ignore[arg-type]
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = dict(start["headers"])  # type: ignore[call-overload]
    assert b"\n" not in headers[b"x-request-id"]
    assert len(headers[b"x-request-id"]) == 32


async def test_log_record_has_request_id(log_stream: io.StringIO) -> None:
    async with _client() as client:
        response = await client.get("/id", headers={"X-Request-ID": "req-42"})
    assert response.status_code == 200
    records = [json.loads(line) for line in log_stream.getvalue().splitlines()]
    mine = next(r for r in records if r["message"] == "inside request")
    assert mine["request_id"] == "req-42"
    assert mine["service"] == "testsvc"


async def test_concurrent_requests_isolated() -> None:
    async with _client() as client:
        responses = await asyncio.gather(
            *(client.get("/id", headers={"X-Request-ID": f"r{i}"}) for i in range(5))
        )
    for i, response in enumerate(responses):
        assert response.json() == {"id": f"r{i}"}


def test_configure_logging_idempotent(log_stream: io.StringIO) -> None:
    root = logging.getLogger()
    before = len(root.handlers)
    configure_logging(ServiceSettings())
    assert len(root.handlers) == before
