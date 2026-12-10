import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import Annotated
from uuid import UUID, uuid4

import docker
import httpx
import pytest
from docker.errors import DockerException
from fastapi import Depends, FastAPI, Header
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from testcontainers.community.postgres import PostgresContainer

from sentinel_platform.app_factory import create_app
from sentinel_platform.auth import Principal
from sentinel_platform.context import tenant_id_var, user_id_var
from sentinel_platform.db import (
    assert_safe_db_role,
    create_engine,
    create_session_factory,
    tenant_rls_sql,
    tenant_session,
)
from sentinel_platform.settings import ServiceSettings

POSTGRES_IMAGE = "postgres:17"
APP_ROLE = "sentinel_app"
APP_PASSWORD = "sentinel_app_password"


async def fake_authenticate(x_tenant: Annotated[UUID, Header()]) -> Principal:
    return Principal(
        subject="tester",
        tenant_id=x_tenant,
        roles=frozenset(),
        email=None,
        is_service=False,
    )


@pytest.fixture(scope="module")
def database_urls() -> Iterator[tuple[str, str]]:
    try:
        docker_client = docker.from_env()
        docker_client.ping()
        docker_client.close()
    except DockerException as exc:
        pytest.skip(f"Docker is unavailable; Postgres integration tests skipped: {exc}")

    container = PostgresContainer(POSTGRES_IMAGE, driver="asyncpg")
    container.start()
    try:
        admin_url = container.get_connection_url()
        app_url = (
            make_url(admin_url)
            .set(username=APP_ROLE, password=APP_PASSWORD)
            .render_as_string(hide_password=False)
        )
        asyncio.run(_prepare_database(admin_url))
        yield admin_url, app_url
    finally:
        container.stop()


async def _prepare_database(admin_url: str) -> None:
    engine = create_engine(admin_url)
    try:
        async with engine.begin() as connection:
            # The unique constraint is DEFERRED: a duplicate is only detected at COMMIT.
            await connection.execute(
                text(
                    "CREATE TABLE tenant_items (tenant_id uuid NOT NULL, name text NOT NULL, "
                    "CONSTRAINT uq_items_name UNIQUE (tenant_id, name) "
                    "DEFERRABLE INITIALLY DEFERRED)"
                )
            )
            await connection.execute(
                text(
                    "CREATE ROLE sentinel_app LOGIN PASSWORD 'sentinel_app_password' "
                    "NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT"
                )
            )
            await connection.execute(text("GRANT CONNECT ON DATABASE test TO sentinel_app"))
            await connection.execute(text("GRANT USAGE ON SCHEMA public TO sentinel_app"))
            await connection.execute(text("GRANT SELECT, INSERT ON tenant_items TO sentinel_app"))
            for statement in tenant_rls_sql("tenant_items"):
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


@pytest.fixture
async def app_engine(database_urls: tuple[str, str]) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(database_urls[1])
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def client(app_engine: AsyncEngine) -> AsyncIterator[httpx.AsyncClient]:
    factory = create_session_factory(app_engine)
    session_dep = tenant_session(factory, fake_authenticate)
    app: FastAPI = create_app(ServiceSettings(), title="t")

    @app.post("/items/{name}")
    async def add_item(
        name: str,
        x_tenant: Annotated[UUID, Header()],
        session: Annotated[AsyncSession, session_dep],
    ) -> dict[str, str | None]:
        await session.execute(
            text("INSERT INTO tenant_items (tenant_id, name) VALUES (:t, :n)"),
            {"t": x_tenant, "n": name},
        )
        return {"tenant": tenant_id_var.get(), "user": user_id_var.get()}

    @app.post("/dup/{name}")
    async def add_duplicate(
        name: str,
        x_tenant: Annotated[UUID, Header()],
        session: Annotated[AsyncSession, session_dep],
    ) -> dict[str, str]:
        for _ in range(2):
            await session.execute(
                text("INSERT INTO tenant_items (tenant_id, name) VALUES (:t, :n)"),
                {"t": x_tenant, "n": name},
            )
        return {"status": "handler finished"}

    @app.get("/items")
    async def list_items(
        session: Annotated[AsyncSession, session_dep],
    ) -> list[str]:
        result = await session.execute(text("SELECT name FROM tenant_items ORDER BY name"))
        return list(result.scalars())

    @app.get("/no-auth-needed")
    async def unused(_: Annotated[Principal, Depends(fake_authenticate)]) -> None: ...

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


async def test_tenant_session_sees_only_own_rows_and_resets_context(
    client: httpx.AsyncClient,
) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()

    created = await client.post("/items/a1", headers={"X-Tenant": str(tenant_a)})
    await client.post("/items/b1", headers={"X-Tenant": str(tenant_b)})

    assert created.status_code == 200
    assert created.json() == {"tenant": str(tenant_a), "user": "tester"}
    assert tenant_id_var.get() is None
    assert user_id_var.get() is None
    seen_a = await client.get("/items", headers={"X-Tenant": str(tenant_a)})
    seen_b = await client.get("/items", headers={"X-Tenant": str(tenant_b)})
    assert seen_a.json() == ["a1"]
    assert seen_b.json() == ["b1"]


async def test_commit_failure_reaches_client_as_5xx_not_200(
    client: httpx.AsyncClient,
) -> None:
    tenant = uuid4()

    response = await client.post("/dup/same", headers={"X-Tenant": str(tenant)})

    # scope="function": the deferred unique violation surfaces at COMMIT, before the
    # response is sent, so the client must not see the handler's 200.
    assert response.status_code == 500
    assert "handler finished" not in response.text
    rows = await client.get("/items", headers={"X-Tenant": str(tenant)})
    assert rows.json() == []


async def test_assert_safe_db_role(database_urls: tuple[str, str], app_engine: AsyncEngine) -> None:
    await assert_safe_db_role(app_engine)

    admin_engine = create_engine(database_urls[0])
    try:
        with pytest.raises(RuntimeError, match="bypasses row-level security"):
            await assert_safe_db_role(admin_engine)
    finally:
        await admin_engine.dispose()
