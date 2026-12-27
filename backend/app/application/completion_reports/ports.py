"""Persistence of the reports for customers (Doc 03 §4.11)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.application.complaints.ports import AssetSummary
from app.domain.work_orders.customer_report import CustomerLines


@dataclass(frozen=True, slots=True, kw_only=True)
class NewCompletionReport:
    complaint_id: UUID
    work_order_id: UUID
    completion_submission_id: UUID
    approval_request_id: UUID
    generator: str
    reference: str
    # As it was called then. The equipment itself can be changed or sold later.
    equipment: AssetSummary | None
    lines: CustomerLines
    choices: Mapping[str, Sequence[int]]
    evidence_ids: Sequence[UUID]


@dataclass(frozen=True, slots=True, kw_only=True)
class CompletionReportRecord:
    id: UUID
    complaint_id: UUID
    work_order_id: UUID
    reference: str
    equipment: AssetSummary | None
    lines: CustomerLines
    evidence_ids: Sequence[UUID]
    # When the job was finished. Before that, no customer sees the report.
    finished_at: datetime | None
    created_at: datetime


class CompletionReportRepository(Protocol):
    """Bound to one organization. Reports are added and never changed. The caller has read the
    complaint for its actor before."""

    def add(self, new: NewCompletionReport) -> UUID: ...

    def for_complaint(
        self, complaint_id: UUID, *, only_finished: bool
    ) -> Sequence[CompletionReportRecord]:
        """The newest first. After a reopening, a complaint has more than one."""
        ...
