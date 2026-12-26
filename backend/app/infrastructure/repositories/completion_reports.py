"""The reports for customers (Doc 03 §4.11)."""

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.application.complaints.ports import AssetSummary
from app.application.completion_reports.ports import CompletionReportRecord, NewCompletionReport
from app.domain.work_orders.customer_report import CustomerLines
from app.domain.work_orders.enums import WorkOrderStatus
from app.infrastructure.database.base import JsonObject
from app.infrastructure.database.models import CompletionReport, WorkOrder
from app.infrastructure.repositories.base import TenantRepository


def _content(new: NewCompletionReport) -> JsonObject:
    equipment = None
    if new.equipment is not None:
        equipment = {**asdict(new.equipment), "id": str(new.equipment.id)}
    return {
        "reference": new.reference,
        "equipment": equipment,
        "work_performed": list(new.lines.work_performed),
        "parts_used": list(new.lines.parts_used),
        "observations": list(new.lines.observations),
    }


def _equipment(saved: Mapping[str, Any] | None) -> AssetSummary | None:
    return None if saved is None else AssetSummary(**{**saved, "id": UUID(saved["id"])})


def _record(row: CompletionReport, finished_at: datetime | None) -> CompletionReportRecord:
    content = row.content
    return CompletionReportRecord(
        id=row.id,
        complaint_id=row.complaint_id,
        work_order_id=row.work_order_id,
        reference=content["reference"],
        equipment=_equipment(content["equipment"]),
        lines=CustomerLines(
            work_performed=tuple(content["work_performed"]),
            parts_used=tuple(content["parts_used"]),
            observations=tuple(content["observations"]),
        ),
        evidence_ids=tuple(UUID(one) for one in row.evidence_item_ids),
        finished_at=finished_at,
        created_at=row.created_at,
    )


class SqlCompletionReportRepository:
    """Implements ``app.application.completion_reports.ports.CompletionReportRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._rows = TenantRepository(CompletionReport, session, organization_id)

    def add(self, new: NewCompletionReport) -> UUID:
        row = self._rows.add(
            CompletionReport(
                complaint_id=new.complaint_id,
                work_order_id=new.work_order_id,
                completion_submission_id=new.completion_submission_id,
                approval_request_id=new.approval_request_id,
                generator=new.generator,
                content=_content(new),
                choices={name: list(lines) for name, lines in new.choices.items()},
                evidence_item_ids=[str(one) for one in new.evidence_ids],
            )
        )
        return row.id

    def for_complaint(
        self, complaint_id: UUID, *, only_finished: bool
    ) -> Sequence[CompletionReportRecord]:
        statement = (
            self._rows.query()
            .with_only_columns(CompletionReport, WorkOrder.status, WorkOrder.completed_at)
            .join(WorkOrder, WorkOrder.id == CompletionReport.work_order_id)
            .where(CompletionReport.complaint_id == complaint_id)
            .order_by(CompletionReport.created_at.desc(), CompletionReport.id.desc())
        )
        if only_finished:
            statement = statement.where(WorkOrder.status == WorkOrderStatus.COMPLETED)
        return [
            _record(report, completed_at if status is WorkOrderStatus.COMPLETED else None)
            for report, status, completed_at in self._session.execute(statement)
        ]
