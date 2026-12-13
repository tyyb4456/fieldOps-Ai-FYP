"""Asset types and customer equipment (Doc 03 §4.3, §4.17)."""

from datetime import date
from uuid import UUID

from sqlalchemy import CheckConstraint, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.assets.enums import AssetStatus, SkillRequirement
from app.infrastructure.database.base import (
    CreatedAtMixin,
    TenantBase,
    TimestampMixin,
    VersionMixin,
    enum_type,
    tenant_fk,
)


class AssetType(VersionMixin, TimestampMixin, TenantBase):
    __tablename__ = "asset_types"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "code"),
        CheckConstraint("code ~ '^[A-Z0-9_-]{2,40}$'", name="code_format"),
    )

    code: Mapped[str]
    name: Mapped[str]
    active: Mapped[bool] = mapped_column(default=True)


class AssetTypeSkill(CreatedAtMixin, TenantBase):
    """What a job on this kind of equipment needs. Copied to each new work order."""

    __tablename__ = "asset_type_skills"
    __table_args__ = (
        UniqueConstraint("asset_type_id", "skill_id"),
        tenant_fk("asset_type_skills", "asset_type_id", "asset_types"),
        tenant_fk("asset_type_skills", "skill_id", "skill_catalog"),
    )

    asset_type_id: Mapped[UUID]
    skill_id: Mapped[UUID]
    requirement: Mapped[SkillRequirement] = mapped_column(
        enum_type(SkillRequirement, "requirement")
    )


class Asset(VersionMixin, TimestampMixin, TenantBase):
    __tablename__ = "assets"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "external_ref"),
        tenant_fk("assets", "customer_account_id", "customer_accounts"),
        tenant_fk("assets", "asset_type_id", "asset_types"),
        tenant_fk("assets", "service_region_id", "service_regions"),
        Index(None, "organization_id", "customer_account_id"),
        # Not unique: a duplicate serial number is a warning, not an error.
        Index(None, "organization_id", "manufacturer", "serial_number"),
    )

    customer_account_id: Mapped[UUID]
    asset_type_id: Mapped[UUID]
    service_region_id: Mapped[UUID | None]
    external_ref: Mapped[str | None]
    manufacturer: Mapped[str | None]
    model: Mapped[str | None]
    serial_number: Mapped[str | None]
    site_address: Mapped[str | None]
    location: Mapped[str | None]
    install_date: Mapped[date | None]
    notes: Mapped[str | None]
    status: Mapped[AssetStatus] = mapped_column(
        enum_type(AssetStatus, "status"), default=AssetStatus.ACTIVE
    )
