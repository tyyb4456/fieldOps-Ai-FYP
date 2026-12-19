"""The technical investigation of a complaint (Doc 06 §5.1, Doc 07 §12; ADR 0011 decisions 7, 8).

The report is advice for the admin and the technician. It never decides anything: the route of
the lifecycle does not depend on it, and the lifecycle goes on whatever its status.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

# Limits for one investigation.
SEARCHES = 5
MODEL_CALLS = 6
SECONDS = 90.0

# The longest text of one finding and the most findings of one kind.
FINDING_LENGTH = 500
FINDINGS_PER_KIND = 5
SUMMARY_LENGTH = 600


class InvestigationStatus(StrEnum):
    # No model was asked (``INVESTIGATION_MODEL=off``): only facts from the database.
    PLAIN = "plain"
    # A model wrote findings, and every citation was checked.
    COMPLETED = "completed"
    # A model was to be asked, but there is no usable result.
    UNAVAILABLE = "unavailable"


class UnavailableReason(StrEnum):
    MODEL_ERROR = "model_error"
    BUDGET = "budget"
    TIME_LIMIT = "time_limit"
    CALL_LIMIT = "call_limit"
    INVALID_OUTPUT = "invalid_output"


class Confidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass(frozen=True, slots=True)
class Finding:
    text: str
    # The evidence it rests on; empty for a hypothesis without a source.
    evidence_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Findings:
    hypotheses: tuple[Finding, ...] = ()
    recommended_checks: tuple[Finding, ...] = ()
    safety_cautions: tuple[Finding, ...] = ()
    confidence: Confidence | None = None

    def all(self) -> tuple[Finding, ...]:
        return (*self.hypotheses, *self.recommended_checks, *self.safety_cautions)

    def cited(self) -> frozenset[str]:
        return frozenset(evidence for finding in self.all() for evidence in finding.evidence_ids)


@dataclass(frozen=True, slots=True, kw_only=True)
class Usage:
    searches: int = 0
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class InvestigationOutcome:
    status: InvestigationStatus
    summary: str
    findings: Findings = field(default_factory=Findings)
    # The evidence that the findings cite, as the retrieval service returned it.
    evidence: tuple[dict[str, object], ...] = ()
    usage: Usage = field(default_factory=Usage)
    reason: UnavailableReason | None = None

    def __post_init__(self) -> None:
        if (self.status is InvestigationStatus.UNAVAILABLE) != (self.reason is not None):
            raise ValueError("only an unavailable report has a reason")
        if self.status is not InvestigationStatus.COMPLETED and self.findings.all():
            raise ValueError("only a completed report has findings")


def unknown_citations(findings: Findings, returned: Iterable[str]) -> frozenset[str]:
    """Evidence IDs that the findings cite but this run never returned (Doc 07 §10.6)."""
    return findings.cited() - frozenset(returned)


def unavailable(reason: UnavailableReason, usage: Usage | None = None) -> InvestigationOutcome:
    return InvestigationOutcome(
        status=InvestigationStatus.UNAVAILABLE,
        summary=_UNAVAILABLE[reason],
        usage=usage or Usage(),
        reason=reason,
    )


_UNAVAILABLE = {
    UnavailableReason.MODEL_ERROR: "The automatic investigation could not reach a model.",
    UnavailableReason.BUDGET: "The automatic investigation was skipped: today's limit is used up.",
    UnavailableReason.TIME_LIMIT: "The automatic investigation took too long and was stopped.",
    UnavailableReason.CALL_LIMIT: "The automatic investigation reached its limit of steps.",
    UnavailableReason.INVALID_OUTPUT: (
        "The automatic investigation gave no result that could be checked."
    ),
}
