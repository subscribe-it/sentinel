"""Tenants, sites and domain ownership verification models."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from sentinel_platform.db import Base


class Tenant(Base):
    """A customer account; the root of tenant isolation."""

    __tablename__ = "tenants"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class Site(Base):
    """A domain registered by a tenant and verified before scanning."""

    __tablename__ = "sites"
    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_sites_id_tenant_id"),
        UniqueConstraint("tenant_id", "domain", name="uq_sites_tenant_id_domain"),
        CheckConstraint(
            r"domain = lower(domain) AND domain !~ '^\.|\.$'",
            name="domain_canonical",
        ),
        Index("ix_sites_tenant_id", "tenant_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )
    domain: Mapped[str] = mapped_column(String(253), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class DomainVerification(Base):
    """A DNS TXT challenge proving that a tenant owns a site's domain."""

    __tablename__ = "domain_verifications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["site_id", "tenant_id"],
            ["sites.id", "sites.tenant_id"],
            name="fk_domain_verifications_site_tenant_sites",
            ondelete="CASCADE",
        ),
        CheckConstraint("method IN ('dns_txt')", name="method"),
        CheckConstraint(
            "status IN ('pending', 'verified', 'failed', 'expired')",
            name="status",
        ),
        Index("ix_domain_verifications_tenant_id_site_id", "tenant_id", "site_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    site_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'pending'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
