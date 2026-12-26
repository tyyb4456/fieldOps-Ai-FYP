"""Investigation reports and technician recommendations (Doc 03 §4.12)."""

from collections.abc import Mapping
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.application.investigations.ports import (
    InvestigationRecord,
    RecommendationRecord,
    RecommendedTechnician,
)
from app.application.knowledge.sources import Source
from app.domain.technicians.ranking import RankReason, RankReasonCode
from app.domain.workflows.investigation import (
    Confidence,
    Finding,
    Findings,
    InvestigationOutcome,
    Usage,
)
from app.infrastructure.database.base import JsonObject
from app.infrastructure.database.models import InvestigationReport, TechnicianRecommendation
from app.infrastructure.repositories.base import TenantRepository
from app.infrastructure.repositories.knowledge_sources import shown_sources

_KINDS = ("hypotheses", "recommended_checks", "safety_cautions")


def findings_json(findings: Findings) -> JsonObject:
    data: JsonObject = {
        kind: [
            {"text": finding.text, "evidence_ids": list(finding.evidence_ids)}
            for finding in getattr(findings, kind)
        ]
        for kind in _KINDS
    }
    data["confidence"] = None if findings.confidence is None else findings.confidence.value
    return data


def _findings(data: Mapping[str, Any]) -> Findings:
    def items(kind: str) -> tuple[Finding, ...]:
        return tuple(
            Finding(str(item["text"]), tuple(str(e) for e in item.get("evidence_ids", ())))
            for item in data.get(kind, ())
        )

    confidence = data.get("confidence")
    return Findings(
        hypotheses=items("hypotheses"),
        recommended_checks=items("recommended_checks"),
        safety_cautions=items("safety_cautions"),
        confidence=None if confidence is None else Confidence(confidence),
    )


def _investigation(session: Session, row: InvestigationReport) -> InvestigationRecord:
    # Reports from before Phase 10 have no documents.
    cited = {str(e["evidence_id"]): Source.of(e) for e in row.evidence if "version_id" in e}
    shown = shown_sources(session, row.organization_id, cited.values())
    return InvestigationRecord(
        id=row.id,
        complaint_id=row.complaint_id,
        work_order_id=row.work_order_id,
        workflow_run_id=row.workflow_run_id,
        version=row.version,
        status=row.status,
        reason=row.reason,
        summary=row.summary,
        findings=_findings(row.findings),
        evidence=tuple(row.evidence),
        sources={evidence_id: shown[source] for evidence_id, source in cited.items()},
        usage=Usage(
            searches=row.searches,
            model_calls=row.model_calls,
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            model=row.model,
        ),
        created_at=row.created_at,
    )


def _recommendation(row: TechnicianRecommendation) -> RecommendationRecord:
    return RecommendationRecord(
        id=row.id,
        complaint_id=row.complaint_id,
        work_order_id=row.work_order_id,
        investigation_report_id=row.investigation_report_id,
        version=row.version,
        ranking_version=row.ranking_version,
        candidates=tuple(
            RecommendedTechnician(
                technician_id=UUID(str(item["technician_id"])),
                rank=int(item["rank"]),
                reasons=tuple(
                    RankReason(RankReasonCode(reason["code"]), reason.get("count"))
                    for reason in item["reasons"]
                ),
                snapshot=dict(item.get("snapshot", {})),
            )
            for item in row.candidates
        ),
        ineligible_counts={str(k): int(v) for k, v in row.ineligible_counts.items()},
        warnings=tuple(row.warnings),
        feedback=tuple(row.feedback),
        created_at=row.created_at,
    )


class SqlArtifactRepository:
    """Implements ``app.application.investigations.ports.ArtifactRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id
        self._reports = TenantRepository(InvestigationReport, session, organization_id)
        self._recommendations = TenantRepository(TechnicianRecommendation, session, organization_id)

    def _next_version(
        self, model: type[InvestigationReport] | type[TechnicianRecommendation], complaint_id: UUID
    ) -> int:
        last = self._session.scalar(
            select(func.max(model.version)).where(
                model.organization_id == self._organization_id,
                model.complaint_id == complaint_id,
            )
        )
        return (last or 0) + 1

    def investigation_for(self, work_order_id: UUID) -> InvestigationRecord | None:
        row = self._session.scalars(
            self._reports.query()
            .where(InvestigationReport.work_order_id == work_order_id)
            .order_by(InvestigationReport.version.desc())
            .limit(1)
        ).one_or_none()
        return None if row is None else _investigation(self._session, row)

    def add_investigation(self, values: Mapping[str, object]) -> InvestigationRecord:
        outcome = cast(InvestigationOutcome, values["outcome"])
        complaint_id = cast(UUID, values["complaint_id"])
        row = InvestigationReport(
            organization_id=self._organization_id,
            complaint_id=complaint_id,
            work_order_id=values["work_order_id"],
            workflow_run_id=values.get("workflow_run_id"),
            version=self._next_version(InvestigationReport, complaint_id),
            status=outcome.status,
            reason=outcome.reason,
            summary=outcome.summary,
            findings=findings_json(outcome.findings),
            evidence=[dict(item) for item in outcome.evidence],
            searches=outcome.usage.searches,
            model_calls=outcome.usage.model_calls,
            input_tokens=outcome.usage.input_tokens,
            output_tokens=outcome.usage.output_tokens,
            model=outcome.usage.model,
        )
        return _investigation(self._session, self._reports.add(row))

    def add_recommendation(self, values: Mapping[str, object]) -> RecommendationRecord:
        complaint_id = cast(UUID, values["complaint_id"])
        row = TechnicianRecommendation(
            organization_id=self._organization_id,
            version=self._next_version(TechnicianRecommendation, complaint_id),
            **values,
        )
        return _recommendation(self._recommendations.add(row))

    def recommendation(self, recommendation_id: UUID) -> RecommendationRecord:
        return _recommendation(self._recommendations.get(recommendation_id))
