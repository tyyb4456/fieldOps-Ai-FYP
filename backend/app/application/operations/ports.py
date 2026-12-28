"""The admin's operational questions, in the database (Doc 09 §25.1).

Every number and list comes from the records, never from a conversation. Only admins read these,
so the rows are of the whole organization.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from app.domain.complaints.enums import ComplaintStatus, Priority, Severity
from app.domain.work_orders.enums import BlockerReason, WorkOrderStatus


class ComplaintOrder(StrEnum):
    NEWEST = "newest"
    # The longest in their current status first.
    LONGEST_WAITING = "longest_waiting"


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationsFilter:
    statuses: Collection[ComplaintStatus] | None = None
    priority: Priority | None = None
    severity: Severity | None = None
    # Only those that have had their status since before this time.
    unchanged_since: datetime | None = None
    # Only those whose technician cannot go on.
    is_blocked: bool = False
    text: str | None = None
    # Exactly this one.
    reference: str | None = None
    order: ComplaintOrder = ComplaintOrder.NEWEST


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenBlocker:
    """Why the technician of a job cannot go on now, in their own words."""

    reason: BlockerReason
    description: str
    reported_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationalComplaint:
    id: UUID
    reference: str
    status: ComplaintStatus
    priority: Priority
    severity: Severity | None
    account_name: str
    asset_type: str | None
    description: str
    created_at: datetime
    status_changed_at: datetime
    # Of the open work order, and its technician when one is assigned.
    work_order_reference: str | None
    technician_name: str | None
    blocker: OpenBlocker | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ComplaintStatistics:
    # Of the open complaints, every value also with 0.
    open_by_status: Mapping[ComplaintStatus, int]
    open_by_priority: Mapping[Priority, int]
    # None: the customer did not say.
    open_by_severity: Mapping[Severity | None, int]
    # Since the given time.
    reported: int
    completed: int
    cancelled: int
    rejected: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ActiveWorkOrder:
    id: UUID
    reference: str
    status: WorkOrderStatus
    complaint_id: UUID
    complaint_reference: str
    priority: Priority
    severity: Severity | None
    account_name: str
    technician_id: UUID | None
    technician_name: str | None
    created_at: datetime
    started_at: datetime | None
    # When it got its current status, or something else about it changed.
    updated_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class TroubledRun:
    """The lifecycle of a complaint does not go on by itself."""

    complaint_id: UUID
    failed: bool
    # The class of the error, never its text (ADR 0011 decision 28).
    error_code: str | None
    since: datetime


class OperationalQueries(Protocol):
    def complaints(
        self, wanted: OperationsFilter, *, after_id: UUID | None, limit: int
    ) -> Sequence[OperationalComplaint]: ...

    def complaints_by_id(self, ids: Collection[UUID]) -> Mapping[UUID, OperationalComplaint]: ...

    def statistics(self, *, since: datetime) -> ComplaintStatistics: ...

    def open_work_order_id(self, complaint_id: UUID) -> UUID | None:
        """Without a lock, unlike ``WorkRepository.open_for``."""
        ...

    def work_orders(
        self,
        statuses: Collection[WorkOrderStatus],
        *,
        technician_id: UUID | None,
        after_id: UUID | None,
        limit: int,
    ) -> Sequence[ActiveWorkOrder]:
        """The newest first."""
        ...

    def troubled_runs(self, *, limit: int) -> Sequence[TroubledRun]:
        """Runs of open complaints that failed, or that the reconciler has found stalled and
        that have not moved since. The oldest first."""
        ...
