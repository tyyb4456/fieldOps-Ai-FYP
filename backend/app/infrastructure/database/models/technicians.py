"""Skills, regions, and when technicians work (Doc 03 §4.17)."""

from datetime import date, datetime, time
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, SmallInteger, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.technicians.enums import Proficiency, TimeOffKind, TimeOffSource
from app.infrastructure.database.base import (
    CreatedAtMixin,
    TenantBase,
    TimestampMixin,
    VersionMixin,
    enum_type,
    tenant_fk,
)


class Skill(VersionMixin, TimestampMixin, TenantBase):
    __tablename__ = "skill_catalog"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "code"),
        CheckConstraint("code ~ '^[A-Z0-9_-]{2,40}$'", name="code_format"),
    )

    code: Mapped[str]
    name: Mapped[str]
    description: Mapped[str | None]
    active: Mapped[bool] = mapped_column(default=True)


class ServiceRegion(VersionMixin, TimestampMixin, TenantBase):
    """A named service area, not a map."""

    __tablename__ = "service_regions"
    __table_args__ = (
        UniqueConstraint("organization_id", "id"),
        UniqueConstraint("organization_id", "code"),
        CheckConstraint("code ~ '^[A-Z0-9_-]{2,40}$'", name="code_format"),
    )

    code: Mapped[str]
    name: Mapped[str]
    active: Mapped[bool] = mapped_column(default=True)


class TechnicianSkill(TimestampMixin, TenantBase):
    __tablename__ = "technician_skills"
    __table_args__ = (
        UniqueConstraint("technician_profile_id", "skill_id"),
        tenant_fk("technician_skills", "technician_profile_id", "technician_profiles"),
        tenant_fk("technician_skills", "skill_id", "skill_catalog"),
    )

    technician_profile_id: Mapped[UUID]
    skill_id: Mapped[UUID]
    proficiency: Mapped[Proficiency] = mapped_column(enum_type(Proficiency, "proficiency"))
    # The last day on which the skill counts. NULL: it does not expire.
    valid_until: Mapped[date | None]


class TechnicianRegion(CreatedAtMixin, TenantBase):
    __tablename__ = "technician_regions"
    __table_args__ = (
        UniqueConstraint("technician_profile_id", "service_region_id"),
        tenant_fk("technician_regions", "technician_profile_id", "technician_profiles"),
        tenant_fk("technician_regions", "service_region_id", "service_regions"),
    )

    technician_profile_id: Mapped[UUID]
    service_region_id: Mapped[UUID]


class TechnicianWorkHours(CreatedAtMixin, TenantBase):
    """Local times in the technician's time zone. ``SetTechnicianWorkHours`` refuses overlaps."""

    __tablename__ = "technician_work_hours"
    __table_args__ = (
        UniqueConstraint(
            "technician_profile_id", "weekday", "start_time", name="uq_technician_work_hours_start"
        ),
        tenant_fk("technician_work_hours", "technician_profile_id", "technician_profiles"),
        CheckConstraint("weekday BETWEEN 1 AND 7", name="weekday_iso"),
        # 00:00 as the end means midnight at the end of the day.
        CheckConstraint(
            "end_time > start_time OR end_time = '00:00:00'::time", name="ends_after_start"
        ),
    )

    technician_profile_id: Mapped[UUID]
    weekday: Mapped[int] = mapped_column(SmallInteger)
    start_time: Mapped[time]
    end_time: Mapped[time]


class TechnicianTimeOff(TimestampMixin, TenantBase):
    __tablename__ = "technician_time_off"
    __table_args__ = (
        tenant_fk("technician_time_off", "technician_profile_id", "technician_profiles"),
        CheckConstraint("ends_at > starts_at", name="ends_after_start"),
        Index(
            "ix_technician_time_off_period", "organization_id", "technician_profile_id", "ends_at"
        ),
    )

    technician_profile_id: Mapped[UUID]
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    kind: Mapped[TimeOffKind] = mapped_column(enum_type(TimeOffKind, "kind"))
    # Private. Never shown to customers.
    note: Mapped[str | None]
    source: Mapped[TimeOffSource] = mapped_column(enum_type(TimeOffSource, "source"))
    # NULL when a command created it, such as the demo seed.
    created_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    # A cancelled entry is kept but no longer counts.
    cancelled_at: Mapped[datetime | None]
