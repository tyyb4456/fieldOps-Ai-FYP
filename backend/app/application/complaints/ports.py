"""Persistence that the complaint use cases need."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.common.types import ActorType
from app.domain.complaints.enums import (
    CancelReason,
    ClosedBy,
    ComplaintStatus,
    Priority,
    RelationKind,
    Severity,
)
from app.domain.organizations.enums import Role
from app.domain.organizations.settings import OrganizationSettings
from app.domain.work_orders.enums import WorkOrderStatus


@dataclass(frozen=True, slots=True, kw_only=True)
class ComplaintRecord:
    id: UUID
    reference: str
    customer_account_id: UUID
    created_by_user_id: UUID
    asset_id: UUID | None
    description: str
    summary: str | None
    symptoms: Mapping[str, object] | None
    status: ComplaintStatus
    severity: Severity | None
    # None when the reader may not know it.
    priority: Priority | None
    completed_at: datetime | None
    closed_by: ClosedBy | None
    reopen_count: int
    last_reopened_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason_code: CancelReason | None
    cancel_reason_text: str | None
    related_complaint_id: UUID | None
    relation_kind: RelationKind | None
    version: int
    created_at: datetime
    updated_at: datetime
    # When it got its current status.
    status_changed_at: datetime
    # Since then its words and files are gone, by their age or on request.
    content_deleted_at: datetime | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ListedComplaint(ComplaintRecord):
    """With the names that a list shows."""

    account_name: str
    asset_type: str | None
    asset_reference: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ComplaintFilter:
    """Narrows what the actor may see anyway. None: no limit."""

    statuses: Collection[ComplaintStatus] | None = None
    priority: Priority | None = None
    # In the reference, the description, or the name of the customer account.
    text: str | None = None
    # Exactly this one, for example "FO-3" and not "FO-30".
    reference: str | None = None
    account_ids: Collection[UUID] | None = None
    exclude_id: UUID | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AssetFacts:
    id: UUID
    customer_account_id: UUID
    asset_type_id: UUID
    service_region_id: UUID | None
    active: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class AssetSummary:
    id: UUID
    reference: str | None
    type_name: str
    manufacturer: str | None
    model: str | None
    serial_number: str | None
    site_address: str | None
    location: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class OwnAsset(AssetSummary):
    """Something that a customer can report a problem with."""

    customer_account_id: UUID
    account_name: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ComplaintLink:
    id: UUID
    reference: str
    status: ComplaintStatus


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkOrderLink:
    id: UUID
    reference: str
    status: WorkOrderStatus


@dataclass(frozen=True, slots=True, kw_only=True)
class NoteRecord:
    """Text that a customer wrote. It is data, never an instruction."""

    id: UUID
    body: str
    author_name: str
    created_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class ComplaintView:
    """A complaint with the names a person needs. Links only to what the actor may see."""

    complaint: ComplaintRecord
    account_name: str
    reported_by: str
    asset: AssetSummary | None
    # An open work order on which a technician has started at least once.
    work_started: bool
    confirmation_due_at: datetime | None
    related_to: ComplaintLink | None
    follow_ups: Sequence[ComplaintLink] = field(default=())
    work_orders: Sequence[WorkOrderLink] = field(default=())
    # Oldest first.
    notes: Sequence[NoteRecord] = field(default=())


@dataclass(frozen=True, slots=True, kw_only=True)
class TimelineEntry:
    id: UUID
    at: datetime
    previous_status: ComplaintStatus | None
    status: ComplaintStatus
    reason: str | None
    actor_type: ActorType
    # None when the system did it, or when the reader may not know it.
    actor_name: str | None
    # A member of the complaint's customer account.
    by_customer: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class StatusChange:
    """One entry of the history. The customer can read the reason."""

    id: UUID
    status: ComplaintStatus
    reason: str | None
    # Nothing happened to the complaint after it.
    is_newest: bool


class ComplaintLifecycleRepository(Protocol):
    """Every read of a complaint returns only what the actor may see (Doc 04 §7)."""

    def settings(self) -> OrganizationSettings: ...

    def next_reference(self, prefix: str) -> str:
        """``FO-12``. Two callers never get the same number."""
        ...

    def find_asset(self, asset_id: UUID, *, lock: bool = False) -> AssetFacts | None:
        """Any asset of the organization. The caller checks whose it is."""
        ...

    def asset_summary(self, asset_id: UUID) -> AssetSummary:
        """Also of one that is no longer in use. The caller checks whose it is."""
        ...

    def own_assets(
        self,
        *,
        text: str | None,
        asset_id: UUID | None = None,
        after_id: UUID | None,
        limit: int,
    ) -> Sequence[OwnAsset]:
        """Active assets of the actor's active customer accounts, ordered by their type.
        ``asset_id``: only this one."""
        ...

    def lock_account(self, account_id: UUID) -> bool:
        """Whether it is active. Complaints of one account are created one after another."""
        ...

    def get(self, complaint_id: UUID, *, lock: bool = False) -> ComplaintRecord:
        """Raises ``NotFoundError`` for a missing complaint and for one the actor may not see."""
        ...

    def insert(self, values: Mapping[str, object]) -> ComplaintRecord: ...

    def update(self, complaint_id: UUID, values: Mapping[str, object]) -> ComplaintRecord:
        """Never for the status: that is ``change_status``."""
        ...

    def change_status(
        self, complaint_id: UUID, status: ComplaintStatus, values: Mapping[str, object]
    ) -> ComplaintRecord:
        """Only ``app.application.lifecycle`` calls this, after the transition policy."""
        ...

    def add_history(
        self,
        complaint_id: UUID,
        *,
        previous: ComplaintStatus | None,
        new: ComplaintStatus,
        reason: str | None,
    ) -> UUID:
        """The ID of the entry."""
        ...

    def changes(self, history_ids: Collection[UUID]) -> Mapping[UUID, StatusChange]:
        """These entries, without those of complaints that the actor may not see."""
        ...

    def add_note(
        self,
        complaint_id: UUID,
        body: str,
        *,
        author_role: Role,
        evidence_ids: Sequence[UUID] = (),
    ) -> NoteRecord:
        """The author is the actor of the unit of work."""
        ...

    def note(self, note_id: UUID) -> NoteRecord: ...

    def has_work_order(self, complaint_id: UUID) -> bool: ...

    def same_asset(self, account_id: UUID, asset_id: UUID) -> Sequence[ComplaintRecord]:
        """Newest first. All statuses."""
        ...

    def view(self, complaint_id: UUID) -> ComplaintView: ...

    def views(self, complaint_ids: Collection[UUID]) -> Mapping[UUID, ComplaintView]:
        """All at once, so a list does not ask the database for each of its rows. What the actor
        may not see is left out."""
        ...

    def page(
        self, wanted: ComplaintFilter, *, after_id: UUID | None, limit: int
    ) -> Sequence[ListedComplaint]:
        """Newest first."""
        ...

    def count_by_status(
        self,
        *,
        statuses: Collection[ComplaintStatus] | None = None,
        severity: Severity | None = None,
    ) -> Mapping[ComplaintStatus, int]:
        """Statuses without a complaint are left out."""
        ...

    def timeline(
        self, complaint_id: UUID, *, after_id: UUID | None, limit: int
    ) -> Sequence[TimelineEntry]:
        """Oldest first."""
        ...
