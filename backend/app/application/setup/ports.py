"""Persistence that the setup use cases need (Doc 03 §4.17)."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.domain.assets.enums import SkillRequirement
from app.domain.organizations.enums import MembershipStatus, StaffRole
from app.domain.technicians.availability import Period, WorkShift
from app.domain.technicians.eligibility import HeldSkill, TechnicianFacts
from app.domain.technicians.enums import TimeOffKind, TimeOffSource


@dataclass(frozen=True, slots=True, kw_only=True)
class SetupRecord:
    id: UUID
    version: int
    values: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    code: str
    active: bool


class SetupTable(Protocol):
    """One kind of setup record, found by its ID or by the reference that people use for it."""

    @property
    def key(self) -> str:
        """Name of the reference field, such as ``code`` or ``account_ref``."""
        ...

    def lock(self, record_id: UUID) -> SetupRecord:
        """Raises ``NotFoundError`` for a missing record and for another organization's."""
        ...

    def lock_by_key(self, key: str) -> SetupRecord | None: ...

    def ids(self, keys: Iterable[str]) -> Mapping[str, UUID]:
        """By their reference. Unknown ones are left out."""
        ...

    def insert(self, values: Mapping[str, object]) -> SetupRecord: ...

    def update(self, record_id: UUID, values: Mapping[str, object]) -> SetupRecord:
        """Always raises the version, also when only a list that belongs to it changed."""
        ...


class CatalogTable(SetupTable, Protocol):
    def entries(self, ids: Iterable[UUID]) -> Mapping[UUID, CatalogEntry]:
        """Unknown IDs are left out."""
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class SetupPerson:
    user_id: UUID
    email: str
    display_name: str
    phone: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ContactAccess:
    status: MembershipStatus
    version: int


class PeopleRepository(Protocol):
    """People are shared by all organizations, so an admin can change very little here."""

    def get(self, user_id: UUID) -> SetupPerson: ...

    def find_by_email(self, email: str) -> SetupPerson | None: ...

    def add_invited(self, *, email: str, display_name: str, phone: str | None) -> SetupPerson: ...

    def may_be_edited(self, user_id: UUID, *, lock: bool = True) -> bool:
        """Only before the first sign-in, and only if no other organization knows them. The
        lock keeps a first sign-in from happening between this check and a change."""
        ...

    def update(self, user_id: UUID, *, display_name: str, phone: str | None) -> None: ...

    def staff_role(self, user_id: UUID) -> StaffRole | None: ...

    def add_technician_membership(self, user_id: UUID) -> None: ...

    def lock_contact(self, account_id: UUID, user_id: UUID) -> ContactAccess | None: ...

    def add_contact(self, account_id: UUID, user_id: UUID) -> ContactAccess: ...

    def set_contact_status(
        self, account_id: UUID, user_id: UUID, status: MembershipStatus
    ) -> ContactAccess: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class TimeOffEntry:
    id: UUID
    period: Period
    kind: TimeOffKind
    source: TimeOffSource
    cancelled_at: datetime | None


class TechnicianRepository(Protocol):
    def facts(
        self, *, now: datetime, technician_ids: Iterable[UUID] | None = None
    ) -> Sequence[TechnicianFacts]:
        """What the eligibility rules look at. Everyone, if no IDs are given."""
        ...

    def lock_for_assignment(self, technician_id: UUID) -> None:
        """Nobody changes their data, their membership, or their number of jobs until the
        transaction ends. Raises ``NotFoundError``."""
        ...

    def id_for_user(self, user_id: UUID) -> UUID | None: ...

    def open_work_orders(self, technician_id: UUID) -> Sequence[str]: ...

    def skills(self, technician_id: UUID) -> Sequence[HeldSkill]: ...

    def replace_skills(self, technician_id: UUID, skills: Sequence[HeldSkill]) -> None: ...

    def region_ids(self, technician_id: UUID) -> frozenset[UUID]: ...

    def replace_regions(self, technician_id: UUID, region_ids: Iterable[UUID]) -> None: ...

    def work_hours(self, technician_id: UUID) -> Sequence[WorkShift]: ...

    def replace_work_hours(self, technician_id: UUID, shifts: Sequence[WorkShift]) -> None: ...

    def time_off(self, technician_id: UUID) -> Sequence[TimeOffEntry]: ...

    def add_time_off(
        self,
        technician_id: UUID,
        *,
        period: Period,
        kind: TimeOffKind,
        note: str | None,
        source: TimeOffSource,
        created_by_user_id: UUID | None,
    ) -> UUID: ...

    def cancel_time_off(self, time_off_id: UUID, *, now: datetime) -> None: ...


class SetupRepository(Protocol):
    @property
    def skills(self) -> CatalogTable: ...
    @property
    def regions(self) -> CatalogTable: ...
    @property
    def asset_types(self) -> CatalogTable: ...
    @property
    def technicians(self) -> SetupTable: ...
    @property
    def customer_accounts(self) -> SetupTable: ...
    @property
    def assets(self) -> SetupTable: ...

    def asset_type_skills(self, asset_type_id: UUID) -> Mapping[UUID, SkillRequirement]: ...

    def replace_asset_type_skills(
        self, asset_type_id: UUID, skills: Mapping[UUID, SkillRequirement]
    ) -> None: ...

    def has_asset_with_serial(
        self, *, manufacturer: str, serial_number: str, except_id: UUID
    ) -> bool: ...
