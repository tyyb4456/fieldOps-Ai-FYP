"""Customer equipment (Doc 03 §4.3, §4.17)."""

from uuid import UUID

from sqlalchemy import Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.assets.enums import AssetStatus
from app.infrastructure.database.base import (
    Base,
    IdMixin,
    TenantMixin,
    TimestampMixin,
    VersionMixin,
    enum_type,
    tenant_fk,
)


class Asset(IdMixin, TenantMixin, VersionMixin, TimestampMixin, Base):
    """``asset_type_id`` and ``service_region_id`` arrive in Phase 3 with their tables."""

    __tablename__ = "assets"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "external_ref"),
        tenant_fk("assets", "customer_account_id", "customer_accounts"),
        Index(None, "organization_id", "customer_account_id"),
        # Not unique: a duplicate serial number is a warning, not an error.
        Index(None, "organization_id", "manufacturer", "serial_number"),
    )

    customer_account_id: Mapped[UUID]
    external_ref: Mapped[str | None]
    manufacturer: Mapped[str | None]
    model: Mapped[str | None]
    serial_number: Mapped[str | None]
    site_address: Mapped[str | None]
    location: Mapped[str | None]
    notes: Mapped[str | None]
    status: Mapped[AssetStatus] = mapped_column(
        enum_type(AssetStatus, "status"), default=AssetStatus.ACTIVE
    )
