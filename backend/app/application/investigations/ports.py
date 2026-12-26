"""What the workflow saves on its way to the assignment review (Doc 03 §4.12)."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.application.knowledge.sources import ShownSource
from app.domain.technicians.ranking import RankReason
from app.domain.workflows.investigation import (
    Findings,
    InvestigationStatus,
    UnavailableReason,
    Usage,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class InvestigationRecord:
    id: UUID
    complaint_id: UUID
    work_order_id: UUID
    workflow_run_id: UUID | None
    version: int
    status: InvestigationStatus
    reason: UnavailableReason | None
    summary: str
    findings: Findings
    evidence: tuple[Mapping[str, object], ...]
    # By the ID that the findings cite, as the documents are now.
    sources: Mapping[str, ShownSource]
    usage: Usage
    created_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class RecommendedTechnician:
    technician_id: UUID
    rank: int
    reasons: tuple[RankReason, ...]
    # The facts the rank came from, as they were then.
    snapshot: Mapping[str, object]


@dataclass(frozen=True, slots=True, kw_only=True)
class RecommendationRecord:
    id: UUID
    complaint_id: UUID
    work_order_id: UUID
    investigation_report_id: UUID | None
    version: int
    ranking_version: str
    candidates: tuple[RecommendedTechnician, ...]
    # When nobody is eligible: how many technicians fail each rule, and what the job lacks.
    ineligible_counts: Mapping[str, int]
    warnings: tuple[str, ...]
    # The admins' comments on earlier rejections of this work order. Staff only.
    feedback: tuple[str, ...]
    created_at: datetime


class ArtifactRepository(Protocol):
    def investigation_for(self, work_order_id: UUID) -> InvestigationRecord | None:
        """The newest report of the work order."""
        ...

    def add_investigation(self, values: Mapping[str, object]) -> InvestigationRecord:
        """The caller holds the lock on the complaint, so the version is safe."""
        ...

    def add_recommendation(self, values: Mapping[str, object]) -> RecommendationRecord: ...

    def recommendation(self, recommendation_id: UUID) -> RecommendationRecord: ...
