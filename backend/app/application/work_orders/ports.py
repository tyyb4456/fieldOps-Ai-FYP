"""Persistence of work orders and everything that belongs to them (Doc 03 §4.8 to §4.12)."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from app.domain.assets.enums import SkillRequirement
from app.domain.technicians.eligibility import JobSkill
from app.domain.work_orders.completion import CompletionContent
from app.domain.work_orders.enums import (
    AssignmentStatus,
    BlockerEnd,
    BlockerReason,
    ValidationResult,
    WorkOrderStatus,
    WorkUpdateType,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkOrderRecord:
    id: UUID
    complaint_id: UUID
    reference: str
    status: WorkOrderStatus
    instructions: str | None
    scheduled_start: datetime | None
    scheduled_end: datetime | None
    # When a technician first started. It stays after a release.
    started_at: datetime | None
    completed_at: datetime | None
    version: int
    created_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class AssignmentRecord:
    id: UUID
    work_order_id: UUID
    technician_id: UUID
    technician_user_id: UUID
    technician_name: str
    status: AssignmentStatus
    assigned_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None


@dataclass(frozen=True, slots=True, kw_only=True)
class NewWorkUpdate:
    update_type: WorkUpdateType
    description: str
    value: Decimal | None = None
    unit: str | None = None
    observed_at: datetime | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkUpdateRecord:
    id: UUID
    update_type: WorkUpdateType
    description: str
    value: Decimal | None
    unit: str | None
    observed_at: datetime | None
    author_name: str
    created_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class BlockerRecord:
    id: UUID
    reason: BlockerReason
    description: str
    reported_by: str
    reported_at: datetime
    # All empty while it is open.
    ended_at: datetime | None
    ended_how: BlockerEnd | None
    # Also empty when no person ended it.
    ended_by: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class SubmissionRecord:
    id: UUID
    work_order_id: UUID
    version: int
    content: CompletionContent
    validation_result: ValidationResult
    missing_fields: Sequence[str]
    submitted_by_user_id: UUID
    submitted_by: str
    created_at: datetime


class WorkRepository(Protocol):
    """``get`` and ``assigned_page`` return only what the actor may see (Doc 04 §7). The rest
    takes the ID of a work order that the caller has read with one of them, with
    ``open_for``, or with ``completed_for``."""

    def get(self, work_order_id: UUID, *, lock: bool = False) -> WorkOrderRecord:
        """Raises ``NotFoundError`` for a missing one and for one the actor may not see."""
        ...

    def open_for(self, complaint_id: UUID) -> WorkOrderRecord | None:
        """The work order that is not finished, locked. A complaint has at most one."""
        ...

    def completed_for(self, complaint_id: UUID) -> Sequence[WorkOrderRecord]:
        """The finished work of this complaint, oldest first. One for each pass."""
        ...

    def assigned_page(
        self,
        *,
        statuses: Collection[WorkOrderStatus] | None,
        reference: str | None = None,
        after_id: UUID | None,
        limit: int,
    ) -> Sequence[WorkOrderRecord]:
        """Work orders of the actor as a technician, newest first. ``reference``: only this one."""
        ...

    def insert(self, values: Mapping[str, object]) -> WorkOrderRecord: ...

    def change_status(
        self, work_order_id: UUID, status: WorkOrderStatus, values: Mapping[str, object]
    ) -> WorkOrderRecord:
        """Only ``app.application.lifecycle`` calls this, after the transition policy."""
        ...

    def required_skills(self, work_order_id: UUID) -> tuple[JobSkill, ...]: ...

    def replace_required_skills(
        self, work_order_id: UUID, skills: Mapping[UUID, SkillRequirement]
    ) -> WorkOrderRecord:
        """Also raises the version of the work order."""
        ...

    def open_assignment(self, work_order_id: UUID) -> AssignmentRecord | None:
        """Who is responsible now: ``approved`` or ``active``."""
        ...

    def open_assignments(self, work_order_ids: Collection[UUID]) -> Mapping[UUID, AssignmentRecord]:
        """By work order. The three with a plural are for lists, which ask the database once."""
        ...

    def assignment(self, assignment_id: UUID) -> AssignmentRecord:
        """As it is now, also a cancelled one. Raises ``NotFoundError``."""
        ...

    def assignments(self, work_order_id: UUID) -> Sequence[AssignmentRecord]:
        """Oldest first, also the ones that were cancelled."""
        ...

    def insert_assignment(self, values: Mapping[str, object]) -> AssignmentRecord: ...

    def change_assignment_status(
        self, assignment_id: UUID, status: AssignmentStatus, values: Mapping[str, object]
    ) -> AssignmentRecord:
        """Only ``app.application.lifecycle`` calls this, after the transition policy."""
        ...

    def add_update(self, work_order_id: UUID, update: NewWorkUpdate) -> WorkUpdateRecord:
        """The author is the actor of the unit of work."""
        ...

    def updates(self, work_order_id: UUID) -> Sequence[WorkUpdateRecord]:
        """Oldest first, from every technician who worked on it."""
        ...

    def add_blocker(
        self, work_order_id: UUID, reason: BlockerReason, description: str
    ) -> BlockerRecord:
        """The actor of the unit of work reports it. The caller has checked that none is open."""
        ...

    def end_blocker(self, work_order_id: UUID, how: BlockerEnd) -> BlockerRecord | None:
        """Ends the open one. None: there was none."""
        ...

    def open_blocker(self, work_order_id: UUID) -> BlockerRecord | None:
        """At most one."""
        ...

    def open_blockers(self, work_order_ids: Collection[UUID]) -> Mapping[UUID, BlockerRecord]: ...

    def blockers(self, work_order_id: UUID) -> Sequence[BlockerRecord]:
        """Oldest first, also the ones that ended."""
        ...

    def add_submission(
        self,
        work_order_id: UUID,
        content: CompletionContent,
        *,
        missing_fields: Sequence[str],
        evidence_ids: Sequence[UUID] = (),
    ) -> SubmissionRecord:
        """The next version. Complete when no field is missing."""
        ...

    def submission(self, submission_id: UUID) -> SubmissionRecord: ...

    def submissions(self, work_order_id: UUID) -> Sequence[SubmissionRecord]:
        """Oldest first."""
        ...

    def latest_submissions(
        self, work_order_ids: Collection[UUID]
    ) -> Mapping[UUID, SubmissionRecord]: ...

    def latest_submission(self, work_order_id: UUID) -> SubmissionRecord | None: ...
