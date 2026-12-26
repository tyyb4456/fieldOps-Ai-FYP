"""Which lines of a technician's report the customer reads (ADR 0015, decisions 4 to 8).

Fixed rules, without a model. A line is shown word for word or not at all. The technician's name
and notes, and everything that was only written down during the work, are never a part of it.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from app.common.exceptions import InvalidInputError
from app.domain.work_orders.completion import CompletionContent

# Saved with each report. It changes when the rules here change.
GENERATOR = "rules-1"


@dataclass(frozen=True, slots=True, kw_only=True)
class ReportChoices:
    """What the admin chose. A line is named by its place in the technician's report, which
    never changes. Without any choice: the work and the parts."""

    hidden_work: frozenset[int] = frozenset()
    hidden_parts: frozenset[int] = frozenset()
    shown_observations: frozenset[int] = frozenset()
    file_ids: frozenset[UUID] = frozenset()

    def facts(self) -> dict[str, list[int] | list[str]]:
        """Plain values, always in the same order, for comparing requests."""
        return {**self.lines(), "file_ids": sorted(str(one) for one in self.file_ids)}

    def lines(self) -> dict[str, list[int]]:
        """The choices about lines, as they are saved."""
        return {
            "hidden_work": sorted(self.hidden_work),
            "hidden_parts": sorted(self.hidden_parts),
            "shown_observations": sorted(self.shown_observations),
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class CustomerLines:
    work_performed: tuple[str, ...]
    parts_used: tuple[str, ...]
    observations: tuple[str, ...]


def customer_lines(content: CompletionContent, choices: ReportChoices) -> CustomerLines:
    """Raises for a line that is not there, and when nothing of the work is left."""
    _check("hidden_work", choices.hidden_work, content.work_performed)
    _check("hidden_parts", choices.hidden_parts, content.parts_used)
    _check("shown_observations", choices.shown_observations, content.observations)
    work = _without(content.work_performed, choices.hidden_work)
    if not work:
        raise InvalidInputError(
            "The customer must see at least one line of the work.",
            details={"field": "customer_report.hidden_work"},
        )
    return CustomerLines(
        work_performed=work,
        parts_used=_without(content.parts_used, choices.hidden_parts),
        observations=tuple(
            line
            for index, line in enumerate(content.observations)
            if index in choices.shown_observations
        ),
    )


def _check(name: str, chosen: frozenset[int], lines: Sequence[str]) -> None:
    if not chosen <= set(range(len(lines))):
        raise InvalidInputError(
            "The report does not have this line.", details={"field": f"customer_report.{name}"}
        )


def _without(lines: Sequence[str], hidden: frozenset[int]) -> tuple[str, ...]:
    return tuple(line for index, line in enumerate(lines) if index not in hidden)
