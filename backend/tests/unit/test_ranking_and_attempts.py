"""The ranking of eligible technicians and the cap on assignment reviews (ADR 0011, 9 to 12)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.domain.approvals.attempts import REJECTION_CAP, next_attempt
from app.domain.technicians.eligibility import Assessment, HeldSkill, Ineligibility
from app.domain.technicians.enums import Proficiency
from app.domain.technicians.ranking import RankReason, RankReasonCode, rank_technicians

NOW = datetime(2026, 12, 14, 7, 0, tzinfo=UTC)
HVAC, ELEC, GAS = uuid4(), uuid4(), uuid4()


def _person(
    name: str,
    *,
    levels: tuple[Proficiency, ...] = (Proficiency.QUALIFIED,),
    preferred: int = 0,
    open_jobs: int = 0,
    free_at: datetime | None = NOW,
    technician_id: UUID | None = None,
    reasons: tuple[Ineligibility, ...] = (),
) -> Assessment:
    skills = (HVAC, ELEC)
    return Assessment(
        technician_id=technician_id or uuid4(),
        name=name,
        reasons=reasons,
        missing_skills=(),
        expired_skills=(),
        matched_skills=tuple(
            HeldSkill(skills[i], f"S{i}", level, None) for i, level in enumerate(levels)
        ),
        preferred_skills=tuple(
            HeldSkill(GAS, "GAS", Proficiency.BASIC, None) for _ in range(preferred)
        ),
        region_matches=True,
        open_jobs=open_jobs,
        max_active_jobs=5,
        next_available_start=free_at,
        warnings=(),
    )


def _order(*people: Assessment) -> list[str]:
    by_id = {p.technician_id: p.name for p in people}
    return [by_id[r.technician_id] for r in rank_technicians(people, now=NOW)]


def test_higher_skill_levels_come_first() -> None:
    basic = _person("Basic", levels=(Proficiency.BASIC,))
    expert = _person("Expert", levels=(Proficiency.EXPERT,))
    assert _order(basic, expert) == ["Expert", "Basic"]


def test_then_preferred_skills_then_fewer_open_jobs_then_sooner_free() -> None:
    plain = _person("Plain", open_jobs=0)
    preferred = _person("Preferred", preferred=1, open_jobs=3)
    busy = _person("Busy", open_jobs=2)
    later = _person("Later", open_jobs=0, free_at=NOW + timedelta(hours=3))
    never = _person("Never", open_jobs=0, free_at=None)
    assert _order(never, later, busy, plain, preferred) == [
        "Preferred",
        "Plain",
        "Later",
        "Never",
        "Busy",
    ]


def test_ties_break_by_name_then_id_so_the_order_never_changes() -> None:
    first, second = sorted([uuid4(), uuid4()])
    a = _person("same", technician_id=second)
    b = _person("Same", technician_id=first)
    c = _person("Alpha")
    assert _order(a, b, c) == _order(c, b, a) == ["Alpha", "Same", "same"]


def test_reasons_name_only_facts() -> None:
    expert = _person("Expert", levels=(Proficiency.EXPERT, Proficiency.EXPERT), preferred=1)
    busy = _person("Busy", open_jobs=2, free_at=NOW + timedelta(days=1))
    ranked = {r.technician_id: r for r in rank_technicians([expert, busy], now=NOW)}
    assert ranked[expert.technician_id].rank == 1
    assert ranked[expert.technician_id].reasons == (
        RankReason(RankReasonCode.EXPERT_SKILLS, 2),
        RankReason(RankReasonCode.PREFERRED_SKILLS, 1),
        RankReason(RankReasonCode.OPEN_JOBS, 0),
        RankReason(RankReasonCode.FREE_NOW),
    )
    assert ranked[busy.technician_id].reasons == (RankReason(RankReasonCode.OPEN_JOBS, 2),)


def test_only_eligible_technicians_are_ranked() -> None:
    capped = _person("Capped", reasons=(Ineligibility.JOB_CAP_REACHED,))
    free = _person("Free")
    assert _order(capped, free) == ["Free"]
    assert rank_technicians([], now=NOW) == ()


@pytest.mark.parametrize(
    ("rejections", "number", "manual"),
    [(0, 1, False), (1, 2, False), (2, 3, False), (3, 4, True), (7, 8, True)],
)
def test_after_three_rejections_the_admin_chooses(
    rejections: int, number: int, manual: bool
) -> None:
    assert REJECTION_CAP == 3
    attempt = next_attempt(rejections)
    assert (attempt.number, attempt.manual_selection) == (number, manual)


def test_rejections_cannot_be_negative() -> None:
    with pytest.raises(ValueError, match="negative"):
        next_attempt(-1)
