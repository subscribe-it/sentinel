"""Initial schema: tenants, sites and domain verifications with RLS.

Revision ID: a4f6ff2b9792
Revises:
Create Date: 2026-12-10 14:50:17.954859
"""

import os
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from sentinel_platform.db import tenant_rls_sql

revision: str = "a4f6ff2b9792"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_APP_ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _app_role() -> str:
    """Read and validate the app role name; it is interpolated into GRANT statements."""
    role = os.environ.get("APP_DB_ROLE", "sentinel_app")
    if _APP_ROLE_RE.fullmatch(role) is None:
        raise RuntimeError(f"APP_DB_ROLE must match {_APP_ROLE_RE.pattern!r}, got {role!r}")
    return role


def _require_existing_role(role: str) -> None:
    """Fail before any DDL when infra has not created the app role yet."""
    if op.get_context().as_sql:
        return
    exists = (
        op.get_bind()
        .execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role})
        .scalar()
    )
    if not exists:
        raise RuntimeError(f'APP_DB_ROLE "{role}" does not exist; create the role before migrating')


def upgrade() -> None:
    """Create the stage-1 schema, tenant isolation policies and app-role grants."""
    role = _app_role()
    _require_existing_role(role)

    op.create_table(
        "tenants",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tenants"),
    )

    op.create_table(
        "sites",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("domain", sa.String(length=253), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            r"domain = lower(domain) AND domain !~ '^\.|\.$'",
            name="domain_canonical",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_sites_tenant_id_tenants",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sites"),
        sa.UniqueConstraint("id", "tenant_id", name="uq_sites_id_tenant_id"),
        sa.UniqueConstraint("tenant_id", "domain", name="uq_sites_tenant_id_domain"),
    )
    op.create_index("ix_sites_tenant_id", "sites", ["tenant_id"], unique=False)

    op.create_table(
        "domain_verifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("method", sa.String(length=20), nullable=False),
        sa.Column("token", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("method IN ('dns_txt')", name="method"),
        sa.CheckConstraint(
            "status IN ('pending', 'verified', 'failed', 'expired')",
            name="status",
        ),
        sa.ForeignKeyConstraint(
            ["site_id", "tenant_id"],
            ["sites.id", "sites.tenant_id"],
            name="fk_domain_verifications_site_tenant_sites",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_domain_verifications"),
        sa.UniqueConstraint("token", name="uq_domain_verifications_token"),
    )
    op.create_index(
        "ix_domain_verifications_tenant_id_site_id",
        "domain_verifications",
        ["tenant_id", "site_id"],
        unique=False,
    )

    for table in ("sites", "domain_verifications"):
        for statement in tenant_rls_sql(table):
            op.execute(statement)

    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tenants FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_self ON tenants "
        "USING (id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)"
    )

    op.execute(f"GRANT SELECT ON TABLE tenants TO {role}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE sites TO {role}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE domain_verifications TO {role}")


def downgrade() -> None:
    """Drop everything created by this migration in reverse order."""
    op.drop_table("domain_verifications")
    op.drop_table("sites")
    op.drop_table("tenants")
