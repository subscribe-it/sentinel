import sys
import textwrap
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError

from sentinel_platform.app_factory import create_app
from sentinel_platform.errors import Conflict
from sentinel_platform.settings import ServiceSettings

PROBLEM = "application/problem+json"
ORIGIN = "https://app.example.com"


class Login(BaseModel):
    username: str
    password: str


def _routes() -> APIRouter:
    router = APIRouter()

    @router.post("/login")
    async def login(body: Login) -> dict[str, str]:
        return {"user": body.username}

    @router.get("/conflict")
    async def conflict() -> None:
        raise Conflict("already there")

    @router.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    @router.get("/db-down")
    async def db_down() -> None:
        exc = DBAPIError("SELECT 1", None, OSError("gone"), connection_invalidated=True)
        raise exc

    @router.get("/db-bad-query")
    async def db_bad_query() -> None:
        raise DBAPIError("SELECT 1", None, ValueError("syntax"))

    return router


def _client(**settings: object) -> TestClient:
    app = create_app(ServiceSettings(**settings), title="t", routers=[_routes()])  # type: ignore[arg-type]
    return TestClient(app, raise_server_exceptions=False)


def test_validation_error_is_400_problem_without_client_input() -> None:
    response = _client().post("/login", json={"username": "bob", "password": 12345})

    assert response.status_code == 400
    assert response.headers["content-type"].startswith(PROBLEM)
    body = response.json()
    assert body["errors"]
    for error in body["errors"]:
        assert set(error) == {"loc", "msg", "type"}
    assert "12345" not in response.text
    assert "bob" not in response.text


def test_unknown_route_and_wrong_method_are_problem_json() -> None:
    client = _client()

    not_found = client.get("/nope")
    assert not_found.status_code == 404
    assert not_found.headers["content-type"].startswith(PROBLEM)
    assert not_found.json()["title"] == "Not Found"

    wrong_method = client.get("/login")
    assert wrong_method.status_code == 405
    assert wrong_method.headers["content-type"].startswith(PROBLEM)


def test_domain_error_unchanged_and_unexpected_error_hides_detail() -> None:
    client = _client()

    conflict = client.get("/conflict")
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "already there"

    boom = client.get("/boom")
    assert boom.status_code == 500
    assert boom.headers["content-type"].startswith(PROBLEM)
    assert "secret internal detail" not in boom.text
    assert "detail" not in boom.json()
    assert "x-request-id" in boom.headers


def test_connection_invalidated_is_503_with_retry_after_other_db_errors_500() -> None:
    client = _client()

    down = client.get("/db-down")
    assert down.status_code == 503
    assert down.headers["retry-after"] == "5"
    assert down.headers["content-type"].startswith(PROBLEM)

    assert client.get("/db-bad-query").status_code == 500


def test_cors_disabled_by_default() -> None:
    response = _client().get("/health", headers={"Origin": ORIGIN})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_cors_enabled_allows_only_listed_origins() -> None:
    client = _client(CORS_ENABLED=True, CORS_ORIGINS=[ORIGIN])
    preflight = {
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "Authorization",
    }

    allowed = client.options("/login", headers={"Origin": ORIGIN, **preflight})
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == ORIGIN
    assert allowed.headers["access-control-allow-credentials"] == "true"

    denied = client.options("/login", headers={"Origin": "https://evil.example", **preflight})
    assert "access-control-allow-origin" not in denied.headers

    exposed = client.get("/health", headers={"Origin": ORIGIN})
    assert "x-request-id" in exposed.headers["access-control-expose-headers"].lower()


def test_cors_headers_present_even_when_route_raises() -> None:
    client = _client(CORS_ENABLED=True, CORS_ORIGINS=[ORIGIN])

    response = client.get("/boom", headers={"Origin": ORIGIN})

    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == ORIGIN


def test_cors_wildcard_origin_is_rejected() -> None:
    with pytest.raises(ValueError, match="CORS_ORIGINS"):
        _client(CORS_ENABLED=True, CORS_ORIGINS=["*"])


def test_docs_disabled_in_prod_only() -> None:
    prod = _client(ENV="prod", KEYCLOAK_ISSUER="https://idp/realms/s", KEYCLOAK_AUDIENCE="sentinel")
    assert prod.get("/docs").status_code == 404
    assert prod.get("/openapi.json").status_code == 404
    assert _client().get("/openapi.json").status_code == 200


@pytest.fixture
def module_package(tmp_path: Path) -> Iterator[str]:
    name = f"discovery_pkg_{tmp_path.name.replace('-', '_')}"
    root = tmp_path / name
    for sub, has_api in (("zeta", True), ("alpha", True), ("noapi", False)):
        (root / sub).mkdir(parents=True)
        (root / sub / "__init__.py").write_text("")
        if has_api:
            (root / sub / "api.py").write_text(
                textwrap.dedent(
                    f"""
                    from fastapi import APIRouter

                    router = APIRouter()

                    @router.get("/{sub}")
                    async def read() -> dict[str, str]:
                        return {{"module": "{sub}"}}
                    """
                )
            )
    (root / "__init__.py").write_text("")
    sys.path.insert(0, str(tmp_path))
    try:
        yield name
    finally:
        sys.path.remove(str(tmp_path))
        for module in [m for m in sys.modules if m == name or m.startswith(f"{name}.")]:
            del sys.modules[module]


def test_router_discovery_includes_api_packages_sorted_and_skips_others(
    module_package: str,
) -> None:
    app = create_app(ServiceSettings(), title="t", modules_package=module_package)

    paths = list(app.openapi()["paths"])
    assert "/alpha" in paths
    assert "/zeta" in paths
    assert "/noapi" not in paths
    assert paths.index("/alpha") < paths.index("/zeta")
    assert TestClient(app).get("/alpha").json() == {"module": "alpha"}


def test_lifespan_hooks_run_in_order_and_unwind_in_reverse() -> None:
    events: list[str] = []

    def hook(name: str):
        @asynccontextmanager
        async def lifespan(app: FastAPI) -> AsyncIterator[None]:
            events.append(f"start {name}")
            try:
                yield
            finally:
                events.append(f"stop {name}")

        return lifespan

    app = create_app(ServiceSettings(), title="t", lifespan_hooks=[hook("a"), hook("b")])
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert events == ["start a", "start b"]

    assert events == ["start a", "start b", "stop b", "stop a"]
