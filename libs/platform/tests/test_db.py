import asyncio
from collections.abc import AsyncIterator, Iterator
from uuid import uuid4

import docker
import pytest
from docker.errors import DockerException
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from sentinel_platform.db import (
    Base,
    UnitOfWork,
    create_engine,
    create_session_factory,
    session_dependency,
    set_tenant,
    tenant_rls_sql,
)

POSTGRES_IMAGE = "postgres:17"
APP_ROLE = "sentinel_app"
APP_PASSWORD = "sentinel_app_password"

INSERT_ITEM = text("INSERT INTO tenant_items (tenant_id, name) VALUES (:tenant_id, :name)")


def test_naming_convention_has_stable_alembic_names() -> None:
    assert set(Base.metadata.naming_convention) == {"ix", "uq", "ck", "fk", "pk"}


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://user:pass@localhost:5432/sentinel",
        "postgres://user:pass@localhost:5432/sentinel",
    ],
)
async def test_create_engine_normalises_legacy_postgres_urls(url: str) -> None:
    engine = create_engine(url, pool_size=2, max_overflow=1, pool_timeout=3)
    try:
        assert engine.url.drivername == "postgresql+asyncpg"
        assert engine.url.username == "user"
        assert engine.pool._pre_ping is True
        assert engine.pool._max_overflow == 1
        assert engine.pool._timeout == 3
    finally:
        await engine.dispose()


async def test_session_factory_does_not_expire_on_commit() -> None:
    engine = create_engine("postgresql://user:pass@localhost:5432/sentinel")
    try:
        factory = create_session_factory(engine)
        assert factory.kw["expire_on_commit"] is False
    finally:
        await engine.dispose()


def test_tenant_rls_sql_enables_and_forces_rls() -> None:
    statements = tenant_rls_sql("tenant_items")

    assert len(statements) == 3
    assert "ALTER TABLE tenant_items ENABLE ROW LEVEL SECURITY" in statements
    assert "ALTER TABLE tenant_items FORCE ROW LEVEL SECURITY" in statements
    policy = next(statement for statement in statements if statement.startswith("CREATE POLICY"))
    assert "tenant_isolation" in policy
    assert "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid" in policy
    assert "WITH CHECK" in policy


@pytest.mark.parametrize("table", ["x; DROP TABLE y", "Users", "1table", "a" * 64, ""])
def test_tenant_rls_sql_rejects_unsafe_table_names(table: str) -> None:
    with pytest.raises(ValueError):
        tenant_rls_sql(table)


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
            await connection.execute(
                text("CREATE TABLE tenant_items (tenant_id uuid NOT NULL, name text NOT NULL)")
            )
            await connection.execute(
                text(
                    "CREATE ROLE sentinel_app LOGIN "
                    "PASSWORD 'sentinel_app_password' "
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
async def app_factory(
    database_urls: tuple[str, str],
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_engine(database_urls[1])
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def test_rls_isolates_tenants(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    tenant_a, tenant_b = uuid4(), uuid4()

    async with UnitOfWork(app_factory, tenant_id=tenant_a) as uow:
        await uow.session.execute(INSERT_ITEM, {"tenant_id": tenant_a, "name": "a"})
    async with UnitOfWork(app_factory, tenant_id=tenant_b) as uow:
        await uow.session.execute(INSERT_ITEM, {"tenant_id": tenant_b, "name": "b"})

    async with UnitOfWork(app_factory, tenant_id=tenant_a) as uow:
        result = await uow.session.execute(text("SELECT tenant_id, name FROM tenant_items"))
        assert [tuple(row) for row in result] == [(tenant_a, "a")]

    with pytest.raises(DBAPIError, match="row-level security"):
        async with UnitOfWork(app_factory, tenant_id=tenant_a) as uow:
            await uow.session.execute(INSERT_ITEM, {"tenant_id": tenant_b, "name": "b2"})

    async with UnitOfWork(app_factory) as uow:
        result = await uow.session.execute(text("SELECT tenant_id FROM tenant_items"))
        assert result.all() == []


async def test_unit_of_work_commits_and_rolls_back(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    tenant_id = uuid4()

    with pytest.raises(RuntimeError, match="boom"):
        async with UnitOfWork(app_factory, tenant_id=tenant_id) as uow:
            await uow.session.execute(INSERT_ITEM, {"tenant_id": tenant_id, "name": "rolled-back"})
            raise RuntimeError("boom")

    async with UnitOfWork(app_factory, tenant_id=tenant_id) as uow:
        await uow.session.execute(INSERT_ITEM, {"tenant_id": tenant_id, "name": "committed"})

    async with UnitOfWork(app_factory, tenant_id=tenant_id) as uow:
        result = await uow.session.execute(text("SELECT name FROM tenant_items"))
        assert result.scalars().all() == ["committed"]


async def test_session_dependency_commits_and_rolls_back(
    app_factory: async_sessionmaker[AsyncSession],
) -> None:
    dependency = session_dependency(app_factory)
    committed_tenant, rolled_tenant = uuid4(), uuid4()

    generator = dependency()
    session = await anext(generator)
    await set_tenant(session, committed_tenant)
    await session.execute(INSERT_ITEM, {"tenant_id": committed_tenant, "name": "committed"})
    with pytest.raises(StopAsyncIteration):
        await anext(generator)

    generator = dependency()
    session = await anext(generator)
    await set_tenant(session, rolled_tenant)
    await session.execute(INSERT_ITEM, {"tenant_id": rolled_tenant, "name": "rolled-back"})
    with pytest.raises(RuntimeError, match="handler failed"):
        await generator.athrow(RuntimeError("handler failed"))

    async with UnitOfWork(app_factory, tenant_id=committed_tenant) as uow:
        result = await uow.session.execute(text("SELECT name FROM tenant_items"))
        assert result.scalars().all() == ["committed"]

    async with UnitOfWork(app_factory, tenant_id=rolled_tenant) as uow:
        result = await uow.session.execute(text("SELECT name FROM tenant_items"))
        assert result.all() == []
