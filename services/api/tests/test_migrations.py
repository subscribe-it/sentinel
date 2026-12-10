"""Integration tests for the Alembic migrations, RLS and schema constraints."""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid4

import docker
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from docker.errors import DockerException
from sqlalchemy import text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from testcontainers.community.postgres import PostgresContainer

import sentinel_api.modules.sites.models  # noqa: F401  # registers models on Base.metadata
from sentinel_platform.db import Base, create_engine

POSTGRES_IMAGE = "postgres:17"
APP_ROLE = "sentinel_app"
APP_PASSWORD = "sentinel_app_password"
API_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = API_DIR / "alembic.ini"

OUR_TABLES = {"tenants", "sites", "domain_verifications"}

INSERT_TENANT = text("INSERT INTO tenants (id, name) VALUES (:id, :name)")
INSERT_SITE = text("INSERT INTO sites (id, tenant_id, domain) VALUES (:id, :tenant_id, :domain)")
INSERT_VERIFICATION = text(
    "INSERT INTO domain_verifications "
    "(id, tenant_id, site_id, method, token, status, expires_at) "
    "VALUES (:id, :tenant_id, :site_id, :method, :token, :status, now() + interval '1 hour')"
)
SET_TENANT = text("SELECT set_config('app.tenant_id', :tenant_id, true)")


async def _create_app_role(admin_url: str) -> None:
    engine = create_engine(admin_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    f"CREATE ROLE {APP_ROLE} LOGIN PASSWORD '{APP_PASSWORD}' "
                    "NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT"
                )
            )
    finally:
        await engine.dispose()


@pytest.fixture(scope="module")
def database_urls() -> Iterator[tuple[str, str]]:
    try:
        docker_client = docker.from_env()
        docker_client.ping()
        docker_client.close()
    except DockerException as exc:
        pytest.skip(f"Docker is unavailable; migration integration tests skipped: {exc}")

    container = PostgresContainer(POSTGRES_IMAGE, driver="asyncpg")
    container.start()
    try:
        admin_url = container.get_connection_url()
        app_url = (
            make_url(admin_url)
            .set(username=APP_ROLE, password=APP_PASSWORD)
            .render_as_string(hide_password=False)
        )
        asyncio.run(_create_app_role(admin_url))
        yield admin_url, app_url
    finally:
        container.stop()


def _config() -> Config:
    return Config(str(ALEMBIC_INI))


@pytest.fixture
def alembic_config(
    database_urls: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> Iterator[Config]:
    monkeypatch.setenv("MIGRATIONS_DATABASE_URL", database_urls[0])
    monkeypatch.setenv("APP_DB_ROLE", APP_ROLE)
    config = _config()
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    yield config


async def _upgrade(config: Config, revision: str = "head") -> None:
    # Alembic's env.py calls asyncio.run, so it must not run on the test event loop.
    await asyncio.to_thread(command.upgrade, config, revision)


async def _downgrade(config: Config, revision: str = "base") -> None:
    await asyncio.to_thread(command.downgrade, config, revision)


async def _table_names(admin_url: str) -> set[str]:
    engine = create_engine(admin_url)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            return set(result.scalars())
    finally:
        await engine.dispose()


async def _seed_tenant_site(
    admin_url: str,
    *,
    tenant_id: UUID,
    tenant_name: str,
    site_id: UUID,
    domain: str,
    token: str | None = None,
) -> None:
    """Seed as the owner (superuser): the app role may only read tenants."""
    engine = create_engine(admin_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(INSERT_TENANT, {"id": tenant_id, "name": tenant_name})
            await connection.execute(
                INSERT_SITE, {"id": site_id, "tenant_id": tenant_id, "domain": domain}
            )
            if token is not None:
                await connection.execute(
                    INSERT_VERIFICATION,
                    {
                        "id": uuid4(),
                        "tenant_id": tenant_id,
                        "site_id": site_id,
                        "method": "dns_txt",
                        "token": token,
                        "status": "pending",
                    },
                )
    finally:
        await engine.dispose()


def _metadata_differences(connection: Connection) -> list[object]:
    context = MigrationContext.configure(connection, opts={"compare_type": True})
    differences: list[object] = compare_metadata(context, Base.metadata)
    return differences


async def test_upgrade_creates_tables_with_rls_and_app_grants(
    alembic_config: Config, database_urls: tuple[str, str]
) -> None:
    admin_url, _ = database_urls
    engine = create_engine(admin_url)
    try:
        async with engine.connect() as connection:
            tables = set(
                (
                    await connection.execute(
                        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                    )
                ).scalars()
            )
            assert OUR_TABLES <= tables

            rls = {
                row.relname: (row.relrowsecurity, row.relforcerowsecurity)
                for row in await connection.execute(
                    text(
                        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                        "WHERE relname = ANY(:tables)"
                    ),
                    {"tables": list(OUR_TABLES)},
                )
            }
            assert rls == {
                "tenants": (True, True),
                "sites": (True, True),
                "domain_verifications": (True, True),
            }

            policies = {
                (row.tablename, row.policyname)
                for row in await connection.execute(
                    text(
                        "SELECT tablename, policyname FROM pg_policies WHERE schemaname = 'public'"
                    )
                )
            }
            assert policies == {
                ("tenants", "tenant_self"),
                ("sites", "tenant_isolation"),
                ("domain_verifications", "tenant_isolation"),
            }

            check_names = set(
                (
                    await connection.execute(
                        text(
                            "SELECT c.conname FROM pg_constraint c "
                            "JOIN pg_class t ON t.oid = c.conrelid "
                            "WHERE c.contype = 'c' AND t.relname = ANY(:tables)"
                        ),
                        {"tables": list(OUR_TABLES)},
                    )
                ).scalars()
            )
            assert check_names == {
                "ck_sites_domain_canonical",
                "ck_domain_verifications_method",
                "ck_domain_verifications_status",
            }

            grants = (
                await connection.execute(
                    text(
                        "SELECT "
                        "has_table_privilege(:role, 'tenants', 'SELECT') AS tenants_select, "
                        "has_table_privilege(:role, 'tenants', 'INSERT') AS tenants_insert, "
                        "has_table_privilege(:role, 'sites', 'SELECT') AS sites_select, "
                        "has_table_privilege(:role, 'sites', 'INSERT') AS sites_insert, "
                        "has_table_privilege(:role, 'sites', 'UPDATE') AS sites_update, "
                        "has_table_privilege(:role, 'sites', 'DELETE') AS sites_delete, "
                        "has_table_privilege(:role, 'domain_verifications', 'SELECT') "
                        "AS verifications_select, "
                        "has_table_privilege(:role, 'domain_verifications', 'INSERT') "
                        "AS verifications_insert, "
                        "has_table_privilege(:role, 'domain_verifications', 'UPDATE') "
                        "AS verifications_update, "
                        "has_table_privilege(:role, 'domain_verifications', 'DELETE') "
                        "AS verifications_delete"
                    ),
                    {"role": APP_ROLE},
                )
            ).one()
            assert grants.tenants_select is True
            assert grants.tenants_insert is False
            assert grants.sites_select is True
            assert grants.sites_insert is True
            assert grants.sites_update is True
            assert grants.sites_delete is True
            assert grants.verifications_select is True
            assert grants.verifications_insert is True
            assert grants.verifications_update is True
            assert grants.verifications_delete is True
    finally:
        await engine.dispose()


async def test_upgrade_downgrade_upgrade_is_reversible(
    alembic_config: Config, database_urls: tuple[str, str]
) -> None:
    admin_url, _ = database_urls
    assert OUR_TABLES <= await _table_names(admin_url)

    await _downgrade(alembic_config, "base")
    assert OUR_TABLES.isdisjoint(await _table_names(admin_url))

    await _upgrade(alembic_config, "head")
    assert OUR_TABLES <= await _table_names(admin_url)


async def test_models_match_migration(
    alembic_config: Config, database_urls: tuple[str, str]
) -> None:
    admin_url, _ = database_urls
    engine = create_engine(admin_url)
    try:
        async with engine.connect() as connection:
            assert await connection.run_sync(_metadata_differences) == []
    finally:
        await engine.dispose()


async def test_rls_isolates_tenants_and_hides_rows_without_tenant(
    alembic_config: Config, database_urls: tuple[str, str]
) -> None:
    admin_url, app_url = database_urls
    tenant_a, tenant_b = uuid4(), uuid4()
    site_a, site_b = uuid4(), uuid4()
    await _seed_tenant_site(
        admin_url,
        tenant_id=tenant_a,
        tenant_name="Tenant A",
        site_id=site_a,
        domain="a.example.com",
        token="token-a",
    )
    await _seed_tenant_site(
        admin_url,
        tenant_id=tenant_b,
        tenant_name="Tenant B",
        site_id=site_b,
        domain="b.example.com",
        token="token-b",
    )

    app_engine: AsyncEngine = create_engine(app_url)
    try:
        async with app_engine.begin() as connection:
            await connection.execute(SET_TENANT, {"tenant_id": str(tenant_a)})
            domains = (
                await connection.execute(text("SELECT domain FROM sites ORDER BY domain"))
            ).scalars()
            assert list(domains) == ["a.example.com"]

            tenants = (await connection.execute(text("SELECT id, name FROM tenants"))).all()
            assert [(row.id, row.name) for row in tenants] == [(tenant_a, "Tenant A")]

            verifications = (
                await connection.execute(text("SELECT token FROM domain_verifications"))
            ).scalars()
            assert list(verifications) == ["token-a"]

        with pytest.raises(DBAPIError, match="row-level security"):
            async with app_engine.begin() as connection:
                await connection.execute(SET_TENANT, {"tenant_id": str(tenant_a)})
                await connection.execute(
                    INSERT_SITE,
                    {"id": uuid4(), "tenant_id": tenant_b, "domain": "b2.example.com"},
                )

        async with app_engine.begin() as connection:
            counts = (
                await connection.execute(
                    text(
                        "SELECT "
                        "(SELECT count(*) FROM tenants), "
                        "(SELECT count(*) FROM sites), "
                        "(SELECT count(*) FROM domain_verifications)"
                    )
                )
            ).one()
            assert tuple(counts) == (0, 0, 0)
    finally:
        await app_engine.dispose()


async def test_cross_tenant_verification_is_rejected_by_composite_fk(
    alembic_config: Config, database_urls: tuple[str, str]
) -> None:
    admin_url, app_url = database_urls
    tenant_a, tenant_b = uuid4(), uuid4()
    site_a, site_b = uuid4(), uuid4()
    await _seed_tenant_site(
        admin_url,
        tenant_id=tenant_a,
        tenant_name="Tenant A",
        site_id=site_a,
        domain="a.example.com",
    )
    await _seed_tenant_site(
        admin_url,
        tenant_id=tenant_b,
        tenant_name="Tenant B",
        site_id=site_b,
        domain="b.example.com",
    )

    app_engine = create_engine(app_url)
    try:
        with pytest.raises(IntegrityError, match="fk_domain_verifications_site_tenant_sites"):
            async with app_engine.begin() as connection:
                await connection.execute(SET_TENANT, {"tenant_id": str(tenant_a)})
                await connection.execute(
                    INSERT_VERIFICATION,
                    {
                        "id": uuid4(),
                        "tenant_id": tenant_a,
                        "site_id": site_b,
                        "method": "dns_txt",
                        "token": "cross-tenant-token",
                        "status": "pending",
                    },
                )

        async with app_engine.begin() as connection:
            await connection.execute(SET_TENANT, {"tenant_id": str(tenant_a)})
            await connection.execute(
                INSERT_VERIFICATION,
                {
                    "id": uuid4(),
                    "tenant_id": tenant_a,
                    "site_id": site_a,
                    "method": "dns_txt",
                    "token": "own-tenant-token",
                    "status": "pending",
                },
            )
            tokens = (
                await connection.execute(text("SELECT token FROM domain_verifications"))
            ).scalars()
            assert list(tokens) == ["own-tenant-token"]
    finally:
        await app_engine.dispose()


async def test_constraints_reject_duplicate_domain_invalid_domain_and_method(
    alembic_config: Config, database_urls: tuple[str, str]
) -> None:
    admin_url, _ = database_urls
    tenant_id, site_id = uuid4(), uuid4()
    await _seed_tenant_site(
        admin_url,
        tenant_id=tenant_id,
        tenant_name="Tenant A",
        site_id=site_id,
        domain="example.com",
    )

    engine = create_engine(admin_url)
    try:
        with pytest.raises(IntegrityError, match="uq_sites_tenant_id_domain"):
            async with engine.begin() as connection:
                await connection.execute(
                    INSERT_SITE,
                    {"id": uuid4(), "tenant_id": tenant_id, "domain": "example.com"},
                )

        with pytest.raises(IntegrityError, match="ck_sites_domain_canonical"):
            async with engine.begin() as connection:
                await connection.execute(
                    INSERT_SITE,
                    {"id": uuid4(), "tenant_id": tenant_id, "domain": "Example.com"},
                )

        with pytest.raises(IntegrityError, match="ck_domain_verifications_method"):
            async with engine.begin() as connection:
                await connection.execute(
                    INSERT_VERIFICATION,
                    {
                        "id": uuid4(),
                        "tenant_id": tenant_id,
                        "site_id": site_id,
                        "method": "http_file",
                        "token": "token-http-file",
                        "status": "pending",
                    },
                )

        with pytest.raises(IntegrityError, match="ck_domain_verifications_status"):
            async with engine.begin() as connection:
                await connection.execute(
                    INSERT_VERIFICATION,
                    {
                        "id": uuid4(),
                        "tenant_id": tenant_id,
                        "site_id": site_id,
                        "method": "dns_txt",
                        "token": "token-bad-status",
                        "status": "unknown",
                    },
                )
    finally:
        await engine.dispose()


async def test_migration_rejects_invalid_app_role_name(
    alembic_config: Config,
    database_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_DB_ROLE", "invalid-role; DROP TABLE tenants")
    await _downgrade(alembic_config, "base")

    with pytest.raises(RuntimeError, match="APP_DB_ROLE"):
        await _upgrade(alembic_config, "head")

    assert OUR_TABLES.isdisjoint(await _table_names(database_urls[0]))


async def test_migration_fails_clearly_when_app_role_is_missing(
    alembic_config: Config,
    database_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_DB_ROLE", "missing_app_role")
    await _downgrade(alembic_config, "base")

    with pytest.raises(RuntimeError, match="does not exist"):
        await _upgrade(alembic_config, "head")

    assert OUR_TABLES.isdisjoint(await _table_names(database_urls[0]))


def test_env_requires_migrations_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MIGRATIONS_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="MIGRATIONS_DATABASE_URL"):
        command.upgrade(_config(), "head")


def test_offline_mode_emits_sql(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MIGRATIONS_DATABASE_URL", "postgresql://owner@localhost/sentinel")
    monkeypatch.setenv("APP_DB_ROLE", APP_ROLE)
    command.upgrade(_config(), "head", sql=True)

    output = capsys.readouterr().out
    assert "CREATE TABLE tenants" in output
    assert "CREATE POLICY tenant_isolation ON sites" in output
    assert f"GRANT SELECT ON TABLE tenants TO {APP_ROLE}" in output
