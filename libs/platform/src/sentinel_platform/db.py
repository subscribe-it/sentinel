"""Async engine, Unit of Work, tenant context (SET app.tenant_id) for Row-Level Security."""

import re
from collections.abc import AsyncIterator, Callable
from types import TracebackType
from typing import Annotated
from uuid import UUID

from fastapi import Depends
from fastapi.params import Depends as DependsParam
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from sentinel_platform.auth import Principal, PrincipalDependency
from sentinel_platform.context import tenant_id_var, user_id_var

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# NULLIF is required for pooled connections: after a transaction-local set ends, Postgres
# keeps the GUC as an empty string, and a bare ::uuid cast would error instead of hiding rows.
RLS_POLICY_SQL = (
    "CREATE POLICY tenant_isolation ON {table} "
    "USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid) "
    "WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
)

_TABLE_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class Base(DeclarativeBase):
    """Declarative base with deterministic constraint names for Alembic."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _normalize_database_url(url: str) -> str:
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return f"postgresql+asyncpg://{url.removeprefix(prefix)}"
    return url


def create_engine(
    url: str,
    *,
    pool_size: int = 5,
    max_overflow: int = 5,
    pool_timeout: float = 10,
    echo: bool = False,
) -> AsyncEngine:
    """Create an async engine, accepting the URL forms used by hosted Postgres providers."""
    return create_async_engine(
        _normalize_database_url(url),
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        echo=echo,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def set_tenant(session: AsyncSession, tenant_id: UUID) -> None:
    """Set the tenant for the current transaction; RLS policies read it via current_setting."""
    await session.execute(
        text("SELECT set_config('app.tenant_id', :tid, true)"),
        {"tid": str(tenant_id)},
    )


class UnitOfWork:
    """One transaction per unit of work, with an optional tenant bound before use.

    Subclasses create repositories from ``self.session`` in ``__aenter__`` or expose
    repository factories that accept the session.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        tenant_id: UUID | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._tenant_id = tenant_id
        self._session: AsyncSession | None = None

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("UnitOfWork is not active")
        return self._session

    async def __aenter__(self) -> "UnitOfWork":
        session = self._session_factory()
        self._session = session
        try:
            await session.begin()
            if self._tenant_id is not None:
                await set_tenant(session, self._tenant_id)
        except BaseException:
            self._session = None
            await session.close()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        session = self._session
        if session is None:
            return
        self._session = None
        try:
            if exc_type is None:
                await session.commit()
            else:
                await session.rollback()
        finally:
            await session.close()


def session_dependency(
    factory: async_sessionmaker[AsyncSession],
) -> Callable[[], AsyncIterator[AsyncSession]]:
    """FastAPI dependency: one session per request, commit on success, rollback on error."""

    async def dependency() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except BaseException:
                await session.rollback()
                raise

    return dependency


async def assert_safe_db_role(engine: AsyncEngine) -> None:
    """Refuse to run as a role that bypasses row-level security (superuser or BYPASSRLS)."""
    async with engine.connect() as connection:
        result = await connection.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        )
        row = result.one_or_none()
    if row is None or row.rolsuper or row.rolbypassrls:
        raise RuntimeError("database role bypasses row-level security")


def tenant_session_dependency(
    factory: async_sessionmaker[AsyncSession],
    authenticate: PrincipalDependency,
) -> Callable[..., AsyncIterator[AsyncSession]]:
    """FastAPI dependency: one transaction per request, bound to the caller's tenant.

    Order: authenticate, BEGIN, set tenant (transaction-local), yield the session, COMMIT on
    success, ROLLBACK on any ``BaseException``.

    Use it as ``Depends(dep)`` (or via ``tenant_session``). With the default
    scope FastAPI runs the code after ``yield`` *after* the response is sent, so a failing COMMIT
    would reach the client as 200. With ``scope="function"`` the COMMIT happens before the
    response, and a commit failure becomes a 5xx.
    """

    async def dependency(
        principal: Annotated[Principal, Depends(authenticate)],
    ) -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            tenant_token = tenant_id_var.set(str(principal.tenant_id))
            user_token = user_id_var.set(principal.subject)
            try:
                await session.begin()
                await set_tenant(session, principal.tenant_id)
                yield session
                await session.commit()
            except BaseException:
                await session.rollback()
                raise
            finally:
                user_id_var.reset(user_token)
                tenant_id_var.reset(tenant_token)

    return dependency


def tenant_session(
    factory: async_sessionmaker[AsyncSession],
    authenticate: PrincipalDependency,
) -> DependsParam:
    """Ready-to-use ``Depends`` for a tenant-bound session that commits before the response."""
    dependency: DependsParam = Depends(
        tenant_session_dependency(factory, authenticate), scope="function"
    )
    return dependency


def tenant_rls_sql(table: str) -> list[str]:
    """Return RLS DDL for a table; the table name is validated because DDL cannot bind it."""
    if _TABLE_NAME_RE.fullmatch(table) is None:
        raise ValueError(f"invalid table name: {table!r}")
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        RLS_POLICY_SQL.format(table=table),
    ]
