"""The order in which the eligible technicians are shown (Doc 06 §5.3, ADR 0011 decision 9).

No model takes part. The order comes only from facts that ``find_eligible`` returned, and every
reason names one of them, so an admin can check it. The same input always gives the same order.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from app.domain.technicians.eligibility import Assessment
from app.domain.technicians.enums import Proficiency

RANKING_VERSION = "rules-1"

_LEVEL = {Proficiency.BASIC: 1, Proficiency.QUALIFIED: 2, Proficiency.EXPERT: 3}


class RankReasonCode(StrEnum):
    # How many of the required skills the technician holds as an expert.
    EXPERT_SKILLS = "expert_skills"
    # How many of the preferred skills the technician holds.
    PREFERRED_SKILLS = "preferred_skills"
    # How many jobs are open now; 0 for none.
    OPEN_JOBS = "open_jobs"
    FREE_NOW = "free_now"


@dataclass(frozen=True, slots=True)
class RankReason:
    code: RankReasonCode
    count: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class RankedTechnician:
    technician_id: UUID
    rank: int
    reasons: tuple[RankReason, ...]


def _skill_level(assessment: Assessment) -> int:
    return sum(_LEVEL[skill.proficiency] for skill in assessment.matched_skills)


def _free_now(assessment: Assessment, now: datetime) -> bool:
    start = assessment.next_available_start
    return start is not None and start <= now


def _reasons(assessment: Assessment, now: datetime) -> tuple[RankReason, ...]:
    reasons: list[RankReason] = []
    experts = sum(skill.proficiency is Proficiency.EXPERT for skill in assessment.matched_skills)
    if experts:
        reasons.append(RankReason(RankReasonCode.EXPERT_SKILLS, experts))
    if assessment.preferred_skills:
        preferred = len(assessment.preferred_skills)
        reasons.append(RankReason(RankReasonCode.PREFERRED_SKILLS, preferred))
    reasons.append(RankReason(RankReasonCode.OPEN_JOBS, assessment.open_jobs))
    if _free_now(assessment, now):
        reasons.append(RankReason(RankReasonCode.FREE_NOW))
    return tuple(reasons)


def rank_technicians(
    eligible: Iterable[Assessment], *, now: datetime
) -> tuple[RankedTechnician, ...]:
    """Higher skill levels first, then more preferred skills, then fewer open jobs, then who is
    free sooner. Name and ID only break ties, so the order never depends on the database."""
    people = [assessment for assessment in eligible if assessment.is_eligible]

    def key(assessment: Assessment) -> tuple[object, ...]:
        start = assessment.next_available_start
        return (
            -_skill_level(assessment),
            -len(assessment.preferred_skills),
            assessment.open_jobs,
            start is None,
            start or now,
            assessment.name.casefold(),
            assessment.technician_id,
        )

    return tuple(
        RankedTechnician(
            technician_id=assessment.technician_id,
            rank=position,
            reasons=_reasons(assessment, now),
        )
        for position, assessment in enumerate(sorted(people, key=key), start=1)
    )
