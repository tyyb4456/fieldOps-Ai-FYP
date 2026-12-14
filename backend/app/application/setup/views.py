"""Setup data as the admin screens show it (Doc 09 §26). Read only."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from app.application.invitations.views import InvitationView
from app.application.paging import Page as Page
from app.domain.assets.enums import AssetStatus, SkillRequirement
from app.domain.organizations.enums import CustomerAccountStatus, MembershipStatus
from app.domain.setup.enums import CustomerGap, InvitationState, SetupWarning
from app.domain.setup.readiness import SetupCounts
from app.domain.technicians.availability import Period, WorkShift
from app.domain.technicians.eligibility import JobSkill
from app.domain.technicians.enums import (
    Proficiency,
    TechnicianStatus,
    TimeOffKind,
    TimeOffSource,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class NamedEntry:
    id: UUID
    code: str
    name: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RegionView(NamedEntry):
    active: bool
    version: int


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillView(RegionView):
    description: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class NeededSkill(NamedEntry):
    requirement: SkillRequirement


@dataclass(frozen=True, slots=True, kw_only=True)
class AssetTypeView(RegionView):
    skills: Sequence[NeededSkill]


@dataclass(frozen=True, slots=True, kw_only=True)
class TechnicianFilter:
    status: TechnicianStatus | None = None
    skill_id: UUID | None = None
    region_id: UUID | None = None
    invitation_status: InvitationState | None = None
    warning: SetupWarning | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class TechnicianView:
    id: UUID
    user_id: UUID
    employee_ref: str | None
    name: str
    email: str
    phone: str | None
    # None: the organization's time zone and default limit.
    time_zone: str | None
    max_active_jobs: int | None
    status: TechnicianStatus
    invitation_status: InvitationState
    skill_count: int
    region_count: int
    warnings: Sequence[SetupWarning]
    version: int


@dataclass(frozen=True, slots=True, kw_only=True)
class TechnicianSkillView(NamedEntry):
    proficiency: Proficiency
    valid_until: date | None


@dataclass(frozen=True, slots=True, kw_only=True)
class TechnicianDetails:
    technician: TechnicianView
    skills: Sequence[TechnicianSkillView]
    regions: Sequence[NamedEntry]
    work_hours: Sequence[WorkShift]
    # The one that counts: their own, or the organization's.
    effective_time_zone: str
    # While there are any, the technician cannot be switched off.
    open_work_orders: Sequence[str]
    # Name and phone belong to the person once they have signed in.
    can_edit_person: bool
    # How far they are on the way to their first sign-in, and what the admin can do about it.
    invitation: InvitationView | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class TimeOffView:
    id: UUID
    period: Period
    kind: TimeOffKind
    note: str | None
    source: TimeOffSource
    cancelled_at: datetime | None
    can_cancel: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class TimeOffList:
    # The technician's own clock, for showing and entering the times.
    time_zone: str
    entries: Sequence[TimeOffView]


@dataclass(frozen=True, slots=True, kw_only=True)
class AvailabilityView:
    technician_id: UUID
    name: str
    time_zone: str
    on_shift_now: bool
    time_off_now: bool
    next_available_start: datetime | None
    open_jobs: int
    max_active_jobs: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class CustomerFilter:
    status: CustomerAccountStatus | None = None
    missing: CustomerGap | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CustomerView:
    id: UUID
    account_ref: str | None
    name: str
    contact_email: str | None
    contact_phone: str | None
    address: str | None
    status: CustomerAccountStatus
    # Without those that were switched off or retired.
    contact_count: int
    asset_count: int
    version: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ContactView:
    # Only for the place in the list. Everything else uses the user ID.
    id: UUID
    user_id: UUID
    name: str
    email: str
    phone: str | None
    status: MembershipStatus
    invitation_status: InvitationState
    # Not before they have accepted their invitation.
    can_change_status: bool
    version: int
    invitation: InvitationView | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AssetFilter:
    customer_id: UUID | None = None
    asset_type_id: UUID | None = None
    region_id: UUID | None = None
    status: AssetStatus | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AssetView:
    id: UUID
    customer_account_id: UUID
    customer_name: str
    asset_type_id: UUID
    asset_type_name: str
    service_region_id: UUID | None
    service_region_name: str | None
    external_ref: str | None
    manufacturer: str | None
    model: str | None
    serial_number: str | None
    site_address: str | None
    location: str | None
    install_date: date | None
    notes: str | None
    status: AssetStatus
    version: int


class SetupViews(Protocol):
    """Every list has a fixed order. Lookups raise ``NotFoundError``."""

    def skills(self, page: Page, *, active: bool | None) -> Sequence[SkillView]: ...

    def regions(self, page: Page, *, active: bool | None) -> Sequence[RegionView]: ...

    def asset_types(self, page: Page, *, active: bool | None) -> Sequence[AssetTypeView]: ...

    def technicians(
        self, page: Page, wanted: TechnicianFilter, *, now: datetime
    ) -> Sequence[TechnicianView]: ...

    def technician(self, technician_id: UUID, *, now: datetime) -> TechnicianDetails: ...

    def time_off(self, technician_id: UUID, page: Page, *, now: datetime) -> TimeOffList:
        """The latest first."""
        ...

    def customers(self, page: Page, wanted: CustomerFilter) -> Sequence[CustomerView]: ...

    def customer(self, account_id: UUID) -> CustomerView: ...

    def contacts(self, account_id: UUID, page: Page, *, now: datetime) -> Sequence[ContactView]: ...

    def assets(self, page: Page, wanted: AssetFilter) -> Sequence[AssetView]: ...

    def asset(self, asset_id: UUID) -> AssetView: ...

    # For the setup status. Only records that are not switched off.

    def counts(self) -> SetupCounts: ...

    def asset_type_needs(self) -> Sequence[tuple[JobSkill, ...]]: ...

    def technician_warnings(self, *, now: datetime) -> Mapping[SetupWarning, int]: ...

    def customer_gaps(self) -> Mapping[CustomerGap, int]: ...
