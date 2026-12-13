"""Each rule in Doc 02 §2.29, one by one. The technician here passes all of them at first."""

from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from uuid import uuid4

import pytest

from app.common.exceptions import InvalidInputError
from app.domain.assets.enums import SkillRequirement
from app.domain.technicians.availability import (
    Period,
    WorkShift,
    check_work_hours,
)
from app.domain.technicians.eligibility import (
    Assessment,
    HeldSkill,
    Ineligibility,
    JobRequirements,
    JobSkill,
    RequirementWarning,
    TechnicianFacts,
    TechnicianWarning,
    assess,
    find_eligible,
)
from app.domain.technicians.enums import Proficiency

NOW = datetime(2026, 12, 14, 7, 0, tzinfo=UTC)  # A Monday; 12:00 in Karachi.
HVAC, ELEC, NORTH = uuid4(), uuid4(), uuid4()
WEEKDAYS = tuple(WorkShift(day, time(9), time(17)) for day in range(1, 6))

AMIR = TechnicianFacts(
    technician_id=uuid4(),
    name="Amir",
    profile_is_active=True,
    account_is_active=True,
    time_zone="Asia/Karachi",
    skills=(HeldSkill(HVAC, "HVAC", Proficiency.EXPERT, None),),
    region_ids=frozenset({NORTH}),
    shifts=WEEKDAYS,
    open_jobs=1,
    max_active_jobs=2,
)
JOB = JobRequirements(skills=(JobSkill(HVAC, "HVAC", SkillRequirement.REQUIRED),), region_id=NORTH)


def _utc(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def _check(facts: TechnicianFacts = AMIR, job: JobRequirements = JOB) -> Assessment:
    return assess(facts, job, now=NOW)


def _skill_until(day: date) -> TechnicianFacts:
    return replace(AMIR, skills=(HeldSkill(HVAC, "HVAC", Proficiency.BASIC, day),))


def test_a_technician_who_meets_every_rule_is_eligible_and_the_facts_are_shown() -> None:
    result = _check()

    assert result.is_eligible
    assert [skill.code for skill in result.matched_skills] == ["HVAC"]
    assert (result.region_matches, result.open_jobs, result.max_active_jobs) == (True, 1, 2)
    assert result.next_available_start == NOW
    assert not result.warnings


@pytest.mark.parametrize(
    ("facts", "reason"),
    [
        (replace(AMIR, profile_is_active=False), Ineligibility.TECHNICIAN_INACTIVE),
        (replace(AMIR, account_is_active=False), Ineligibility.ACCOUNT_NOT_ACTIVE),
        (replace(AMIR, skills=()), Ineligibility.MISSING_SKILL),
        (_skill_until(date(2026, 12, 13)), Ineligibility.EXPIRED_SKILL),
        (replace(AMIR, region_ids=frozenset({uuid4()})), Ineligibility.REGION_NOT_COVERED),
        (replace(AMIR, shifts=()), Ineligibility.NO_WORK_HOURS),
        (replace(AMIR, time_off=(Period(_utc(14, 0), _utc(15, 0)),)), Ineligibility.ON_TIME_OFF),
        (replace(AMIR, open_jobs=2), Ineligibility.JOB_CAP_REACHED),
    ],
    ids=lambda value: value.value if isinstance(value, Ineligibility) else "",
)
def test_each_rule_alone_is_enough_to_refuse(facts: TechnicianFacts, reason: Ineligibility) -> None:
    assert _check(facts).reasons == (reason,)


def test_an_excluded_technician_is_refused() -> None:
    job = replace(JOB, excluded_technician_ids=frozenset({AMIR.technician_id}))

    assert _check(job=job).reasons == (Ineligibility.EXCLUDED,)


def test_all_reasons_are_given_not_only_the_first() -> None:
    facts = replace(AMIR, skills=(), region_ids=frozenset(), open_jobs=5)

    result = _check(facts)

    assert set(result.reasons) == {
        Ineligibility.MISSING_SKILL,
        Ineligibility.REGION_NOT_COVERED,
        Ineligibility.JOB_CAP_REACHED,
    }
    assert result.missing_skills == ("HVAC",)
    assert result.warnings == (TechnicianWarning.NO_REGIONS,)


def test_a_skill_counts_on_its_last_day_in_the_technicians_time_zone() -> None:
    assert _check(_skill_until(date(2026, 12, 14))).is_eligible

    # 20:00 UTC on the 14th is already the 15th in Karachi.
    late = assess(_skill_until(date(2026, 12, 14)), JOB, now=_utc(14, 20))
    assert late.reasons == (Ineligibility.EXPIRED_SKILL,)
    assert late.expired_skills == ("HVAC",)


def test_a_skill_must_still_be_valid_on_the_day_of_the_job() -> None:
    job = replace(JOB, window=Period(_utc(18, 5), _utc(18, 7)))

    assert _check(_skill_until(date(2026, 12, 17)), job).reasons == (Ineligibility.EXPIRED_SKILL,)


def test_preferred_skills_never_refuse_anyone() -> None:
    job = replace(JOB, skills=(*JOB.skills, JobSkill(ELEC, "ELEC", SkillRequirement.PREFERRED)))
    both = replace(AMIR, skills=(*AMIR.skills, HeldSkill(ELEC, "ELEC", Proficiency.BASIC, None)))

    assert _check(job=job).is_eligible
    assert _check(job=job).preferred_skills == ()
    assert [skill.code for skill in _check(both, job).preferred_skills] == ["ELEC"]


def test_regions_are_not_checked_for_a_job_without_one() -> None:
    result = _check(replace(AMIR, region_ids=frozenset()), replace(JOB, region_id=None))

    assert result.is_eligible
    assert result.region_matches is None


def test_no_cap_means_no_limit() -> None:
    assert _check(replace(AMIR, open_jobs=99, max_active_jobs=None)).is_eligible


@pytest.mark.parametrize(
    ("start", "end", "fits"),
    [
        (_utc(15, 4), _utc(15, 12), True),  # Exactly 09:00 to 17:00 in Karachi.
        (_utc(15, 3, 59), _utc(15, 6), False),
        (_utc(15, 11), _utc(15, 12, 1), False),
        (_utc(19, 5), _utc(19, 6), False),  # Saturday.
        (_utc(15, 11), _utc(16, 5), False),  # Over the night.
    ],
)
def test_a_window_must_fit_into_local_work_hours(
    start: datetime, end: datetime, fits: bool
) -> None:
    reasons = _check(job=replace(JOB, window=Period(start, end))).reasons

    assert reasons == (() if fits else (Ineligibility.OUTSIDE_WORK_HOURS,))


def test_the_same_moment_is_inside_or_outside_depending_on_the_time_zone() -> None:
    job = replace(JOB, window=Period(_utc(15, 5), _utc(15, 6)))  # 10:00 in Karachi.

    assert _check(job=job).is_eligible
    assert _check(replace(AMIR, time_zone="America/New_York"), job).reasons == (
        Ineligibility.OUTSIDE_WORK_HOURS,
    )


def test_work_hours_follow_summer_time() -> None:
    """09:00 in New York is 14:00 UTC in winter and 13:00 UTC in summer."""
    facts = replace(AMIR, time_zone="America/New_York")

    def fits(month: int, day: int, hour: int) -> bool:
        start = datetime(2026, month, day, hour, tzinfo=UTC)
        window = Period(start, start + timedelta(hours=1))
        return _check(facts, replace(JOB, window=window)).is_eligible

    assert (fits(1, 12, 14), fits(1, 12, 13)) == (True, False)
    assert (fits(7, 13, 13), fits(7, 13, 21)) == (True, False)


def test_a_night_shift_is_two_rows_that_are_joined() -> None:
    night = (WorkShift(1, time(22), time(0)), WorkShift(2, time(0), time(6)))
    over_midnight = Period(_utc(14, 18), _utc(14, 22))  # 23:00 to 03:00 in Karachi.

    result = _check(replace(AMIR, shifts=night), replace(JOB, window=over_midnight))

    assert result.is_eligible


def test_someone_who_is_always_at_work_can_take_a_job_of_several_days() -> None:
    always = tuple(WorkShift(day, time(0), time(0)) for day in range(1, 8))
    job = replace(JOB, window=Period(_utc(15, 5), _utc(18, 5)))

    assert _check(replace(AMIR, shifts=always), job).is_eligible


def test_only_time_off_during_the_planned_work_counts() -> None:
    on_leave_today = replace(AMIR, time_off=(Period(_utc(14, 0), _utc(15, 0)),))
    next_week = replace(JOB, window=Period(_utc(21, 5), _utc(21, 6)))
    on_leave_then = replace(AMIR, time_off=(Period(_utc(21, 5, 30), _utc(22, 0)),))

    assert _check(on_leave_today, next_week).is_eligible
    assert _check(on_leave_then, next_week).reasons == (Ineligibility.ON_TIME_OFF,)
    assert _check(on_leave_then).is_eligible


def test_time_off_that_ends_when_the_job_starts_is_no_problem() -> None:
    facts = replace(AMIR, time_off=(Period(_utc(14, 0), _utc(15, 5)),))

    assert _check(facts, replace(JOB, window=Period(_utc(15, 5), _utc(15, 6)))).is_eligible


def test_the_next_free_time_skips_nights_weekends_and_time_off() -> None:
    friday_evening = _utc(18, 15)
    leave_on_monday = replace(AMIR, time_off=(Period(_utc(21, 0), _utc(22, 0)),))

    plain = assess(AMIR, JOB, now=friday_evening)
    after_leave = assess(leave_on_monday, JOB, now=friday_evening)

    assert plain.next_available_start == _utc(21, 4)  # Monday 09:00 in Karachi.
    assert after_leave.next_available_start == _utc(22, 4)
    assert assess(replace(AMIR, shifts=()), JOB, now=NOW).next_available_start is None


def test_the_result_separates_people_and_warns_about_the_job() -> None:
    unskilled = replace(AMIR, technician_id=uuid4(), name="bilal", skills=())

    with_skills = find_eligible([unskilled, AMIR], JOB, now=NOW)
    without = find_eligible([unskilled, AMIR], JobRequirements(), now=NOW)

    assert [a.name for a in with_skills.eligible] == ["Amir"]
    assert [a.name for a in with_skills.not_eligible] == ["bilal"]
    assert not with_skills.warnings
    # Everyone looks suitable, so the admin is warned.
    assert [a.name for a in without.eligible] == ["Amir", "bilal"]
    assert without.warnings == (
        RequirementWarning.NO_REQUIRED_SKILLS,
        RequirementWarning.NO_REGION,
    )


def test_work_hours_must_make_sense() -> None:
    split = [WorkShift(1, time(13), time(17)), WorkShift(1, time(8), time(12))]
    assert [shift.start.hour for shift in check_work_hours(split)] == [8, 13]

    for overlapping in (
        [WorkShift(1, time(8), time(12)), WorkShift(1, time(11), time(15))],
        [WorkShift(1, time(20), time(0)), WorkShift(1, time(21), time(22))],
        [WorkShift(1, time(8), time(12))] * 2,
    ):
        with pytest.raises(InvalidInputError):
            check_work_hours(overlapping)
    for weekday, start, end in ((0, 8, 12), (8, 8, 12), (1, 12, 8), (1, 8, 8)):
        with pytest.raises(InvalidInputError):
            WorkShift(weekday, time(start), time(end))


def test_periods_must_make_sense() -> None:
    with pytest.raises(InvalidInputError):
        Period(NOW, NOW)
    with pytest.raises(InvalidInputError):
        Period(datetime(2026, 1, 1), datetime(2026, 1, 2))  # noqa: DTZ001
