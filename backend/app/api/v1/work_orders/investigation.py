"""The investigation of a job, as reviews, admins and the technician get it."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.api.v1.knowledge.sources import SourceOut
from app.application.investigations.ports import InvestigationRecord
from app.domain.workflows.investigation import (
    Confidence,
    Finding,
    InvestigationStatus,
    UnavailableReason,
)


class FindingOut(BaseModel):
    text: str
    sources: list[SourceOut] = Field(description="Empty: a guess without a source.")


class InvestigationOut(BaseModel):
    """The work order's investigation. Advice only: it decides nothing."""

    investigation_id: UUID
    status: InvestigationStatus
    reason: UnavailableReason | None = Field(description="Only when the status is unavailable.")
    summary: str
    hypotheses: list[FindingOut]
    recommended_checks: list[FindingOut]
    safety_cautions: list[FindingOut]
    confidence: Confidence | None
    searches: int
    created_at: datetime


def investigation_out(report: InvestigationRecord | None) -> InvestigationOut | None:
    if report is None:
        return None

    def items(found: Sequence[Finding]) -> list[FindingOut]:
        return [
            FindingOut(
                text=f.text,
                # Two parts of one page are one source.
                sources=[
                    SourceOut.of(shown)
                    for shown in dict.fromkeys(
                        report.sources[one] for one in f.evidence_ids if one in report.sources
                    )
                ],
            )
            for f in found
        ]

    return InvestigationOut(
        investigation_id=report.id,
        status=report.status,
        reason=report.reason,
        summary=report.summary,
        hypotheses=items(report.findings.hypotheses),
        recommended_checks=items(report.findings.recommended_checks),
        safety_cautions=items(report.findings.safety_cautions),
        confidence=report.findings.confidence,
        searches=report.usage.searches,
        created_at=report.created_at,
    )
