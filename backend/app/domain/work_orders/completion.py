"""When a technician's report is complete, and what to ask if it is not (Doc 03 §4.12)."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from app.common.exceptions import InvalidInputError
from app.domain.information_requests.enums import FieldType
from app.domain.information_requests.fields import Answers, FieldSpec
from app.domain.work_orders.enums import CompletionOutcome

MAX_ENTRIES = 50
MAX_ENTRY = 1000
MAX_TEXT = 4000

_LISTS = ("work_performed", "observations", "parts_used")


@dataclass(frozen=True, slots=True, kw_only=True)
class CompletionContent:
    work_performed: tuple[str, ...] = ()
    observations: tuple[str, ...] = ()
    parts_used: tuple[str, ...] = ()
    outcome: CompletionOutcome | None = None
    outcome_explanation: str | None = None
    technician_notes: str | None = None


def clean_content(content: CompletionContent) -> CompletionContent:
    """Blank text is no text. Raises for text that is too long."""
    lists: dict[str, Any] = {name: _entries(name, getattr(content, name)) for name in _LISTS}
    return replace(
        content,
        **lists,
        outcome_explanation=_text("outcome_explanation", content.outcome_explanation),
        technician_notes=_text("technician_notes", content.technician_notes),
    )


def _entries(name: str, values: Iterable[str]) -> tuple[str, ...]:
    entries = tuple(entry for value in values if (entry := value.strip()))
    if len(entries) > MAX_ENTRIES or any(len(entry) > MAX_ENTRY for entry in entries):
        raise InvalidInputError("This list is too long.", details={"field": name})
    return entries


def _text(name: str, value: str | None) -> str | None:
    cleaned = (value or "").strip() or None
    if cleaned is not None and len(cleaned) > MAX_TEXT:
        raise InvalidInputError("This text is too long.", details={"field": name})
    return cleaned


def missing_fields(content: CompletionContent) -> tuple[str, ...]:
    """Empty for a complete report. Parts and notes are optional."""
    missing = [name for name in ("work_performed", "observations") if not getattr(content, name)]
    if content.outcome is None:
        missing.append("outcome")
    elif content.outcome is CompletionOutcome.NOT_FIXED and content.outcome_explanation is None:
        missing.append("outcome_explanation")
    return tuple(missing)


_ONE_PER_LINE = "One entry per line."
_QUESTIONS = {
    spec.key: spec
    for spec in (
        FieldSpec(key="work_performed", label="What did you do?", hint=_ONE_PER_LINE),
        FieldSpec(key="observations", label="What did you observe?", hint=_ONE_PER_LINE),
        FieldSpec(key="parts_used", label="Which parts did you use?", hint=_ONE_PER_LINE),
        FieldSpec(
            key="outcome",
            label="Is the problem fixed?",
            type=FieldType.CHOICE,
            options=tuple(CompletionOutcome),
        ),
        FieldSpec(
            key="outcome_explanation",
            label="Why is it not fixed?",
            hint="Needed when the problem is not fixed.",
        ),
        FieldSpec(key="technician_notes", label="Anything else?"),
    )
}

# Everything in a report can be corrected. An answer replaces what was there.
CORRECTION_FIELDS = tuple(replace(spec, required=False) for spec in _QUESTIONS.values())


def questions_for(missing: Iterable[str]) -> tuple[FieldSpec, ...]:
    asked = set(missing)
    specs = [_QUESTIONS[key] for key in _QUESTIONS if key in asked]
    if "outcome" in asked:
        # Whether it is needed depends on the answer to the outcome.
        specs.append(replace(_QUESTIONS["outcome_explanation"], required=False))
    return tuple(specs)


def with_answers(content: CompletionContent, answers: Answers) -> CompletionContent:
    """The earlier report with the answers to a question in place of what was there."""
    changes: dict[str, Any] = dict(answers)
    for name in _LISTS:
        if name in changes:
            changes[name] = tuple(str(changes[name]).splitlines())
    if "outcome" in changes:
        changes["outcome"] = CompletionOutcome(changes["outcome"])
        if changes["outcome"] is CompletionOutcome.FIXED:
            # The earlier explanation said why it was not fixed.
            changes.setdefault("outcome_explanation", None)
    return clean_content(replace(content, **changes))


def as_facts(content: CompletionContent) -> Mapping[str, object]:
    """Plain values, for comparing requests."""
    return {
        **{name: list(getattr(content, name)) for name in _LISTS},
        "outcome": content.outcome,
        "outcome_explanation": content.outcome_explanation,
        "technician_notes": content.technician_notes,
    }
