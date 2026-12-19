"""Who investigates a complaint, and what they are told (Doc 07 §12, ADR 0011 decision 7).

The workflow reads the context in one short transaction, asks the investigator outside of any
transaction, and saves the outcome in another one. An investigator never raises for a model,
a limit, or a bad answer: it returns an ``unavailable`` outcome, and the lifecycle goes on.
"""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.application.complaints.ports import AssetSummary
from app.domain.workflows.investigation import (
    SUMMARY_LENGTH,
    InvestigationOutcome,
    InvestigationStatus,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class InvestigationContext:
    """From the database. Only this reaches a model; the agent cannot ask for more."""

    organization_id: UUID
    complaint_id: UUID
    work_order_id: UUID
    complaint_reference: str
    # The customer's own words. Data for a model, never instructions.
    description: str
    asset: AssetSummary | None
    required_skills: tuple[str, ...]
    preferred_skills: tuple[str, ...]
    customer_answers: int
    # A reopened complaint: the earlier visits are part of the story.
    is_reopen: bool
    earlier_visits: int


class Investigator(Protocol):
    def investigate(self, context: InvestigationContext) -> InvestigationOutcome: ...


def _asset(asset: AssetSummary | None) -> str:
    if asset is None:
        return "No asset is linked to this complaint."
    name = " ".join(part for part in (asset.manufacturer, asset.model) if part)
    return f"Asset: {asset.type_name}" + (f", {name}." if name else ".")


def plain_summary(context: InvestigationContext, *, closing: str) -> str:
    """Facts from the database only, for a report that no model wrote."""
    parts = [_asset(context.asset)]
    if context.required_skills:
        parts.append("Required skills: " + ", ".join(context.required_skills) + ".")
    else:
        parts.append("The job requires no skill.")
    if context.preferred_skills:
        parts.append("Preferred skills: " + ", ".join(context.preferred_skills) + ".")
    if context.customer_answers:
        word = "answer" if context.customer_answers == 1 else "answers"
        parts.append(f"The customer gave {context.customer_answers} {word} to questions.")
    if context.is_reopen:
        word = "visit" if context.earlier_visits == 1 else "visits"
        parts.append(f"Reopened after {context.earlier_visits} earlier {word}.")
    parts.append(closing)
    summary = " ".join(parts)
    return summary if len(summary) <= SUMMARY_LENGTH else summary[: SUMMARY_LENGTH - 1] + "…"


OFF = "Automatic investigation is off."


class PlainInvestigator:
    """``INVESTIGATION_MODEL=off``: no model, a report of the facts."""

    def investigate(self, context: InvestigationContext) -> InvestigationOutcome:
        return InvestigationOutcome(
            status=InvestigationStatus.PLAIN, summary=plain_summary(context, closing=OFF)
        )
