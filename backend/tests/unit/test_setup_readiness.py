"""When an organization can assign jobs (Doc 09 §26.7)."""

from dataclasses import replace
from datetime import UTC, date, datetime, time
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from app.domain.assets.enums import SkillRequirement
from app.domain.setup.enums import InvitationState
from app.domain.setup.readiness import (
    IssueCode,
    IssueSeverity,
    SetupCounts,
    SetupFacts,
    SetupStatus,
    check_setup,
)
from app.domain.technicians.availability import Period, WorkShift, is_at_work
from app.domain.technicians.eligibility import HeldSkill, JobSkill, TechnicianFacts
from app.domain.technicians.enums import Proficiency

# A Monday.
NOW = datetime(2026, 12, 14, 10, tzinfo=UTC)
PUMPS, NORTH = uuid4(), uuid4()
NEEDS_PUMPS = (JobSkill(PUMPS, "PUMPS", SkillRequirement.REQUIRED),)
LIKES_PUMPS = (JobSkill(PUMPS, "PUMPS", SkillRequirement.PREFERRED),)
TECHNICIAN = TechnicianFacts(
    technician_id=uuid4(),
    name="Nadia",
    profile_is_active=True,
    account_is_active=True,
    time_zone="UTC",
    skills=(HeldSkill(PUMPS, "PUMPS", Proficiency.QUALIFIED, None),),
    region_ids=frozenset({NORTH}),
    shifts=(WorkShift(1, time(8), time(16)),),
    max_active_jobs=5,
)
ONE_OF_EACH = SetupCounts(
    skills=1, regions=1, asset_types=1, technicians=1, customers=1, contacts=1, assets=1
)
COMPLETE = SetupFacts(
    counts=ONE_OF_EACH,
    technicians=[TECHNICIAN],
    asset_types=[NEEDS_PUMPS],
    technician_warnings={},
    customer_gaps={},
    waiting_people={},
    failed_emails=0,
)


def _codes(status: SetupStatus) -> list[IssueCode]:
    return [issue.code for issue in status.issues]


def test_a_complete_setup_is_ready_and_has_no_issues() -> None:
    status = check_setup(COMPLETE, now=NOW)
    assert (status.ready_for_assignments, status.issues) == (True, [])


def test_an_empty_organization_hears_what_to_add_first() -> None:
    nothing = SetupCounts(
        skills=0, regions=0, asset_types=0, technicians=0, customers=0, contacts=0, assets=0
    )
    status = check_setup(replace(COMPLETE, counts=nothing, technicians=[], asset_types=[]), now=NOW)

    assert status.ready_for_assignments is False
    assert _codes(status) == [
        IssueCode.NO_SKILLS_DEFINED,
        IssueCode.NO_ASSET_TYPES,
        IssueCode.NO_TECHNICIANS,
    ]
    assert {issue.severity for issue in status.issues} == {IssueSeverity.BLOCKER}


@pytest.mark.parametrize(
    "technician",
    [
        replace(TECHNICIAN, account_is_active=False),
        replace(TECHNICIAN, profile_is_active=False),
        replace(TECHNICIAN, shifts=()),
        replace(TECHNICIAN, skills=()),
        replace(
            TECHNICIAN,
            skills=(HeldSkill(PUMPS, "PUMPS", Proficiency.EXPERT, date(2026, 12, 13)),),
        ),
        replace(TECHNICIAN, region_ids=frozenset()),
    ],
    ids=["not signed in", "switched off", "no hours", "no skill", "expired skill", "no region"],
)
def test_not_ready_without_somebody_who_fits(technician: TechnicianFacts) -> None:
    status = check_setup(replace(COMPLETE, technicians=[technician]), now=NOW)
    assert status.ready_for_assignments is False
    assert _codes(status) == [IssueCode.NO_TECHNICIAN_READY]


def test_regions_matter_only_when_there_are_some() -> None:
    somebody = replace(TECHNICIAN, region_ids=frozenset())
    facts = replace(COMPLETE, technicians=[somebody], counts=replace(ONE_OF_EACH, regions=0))
    assert check_setup(facts, now=NOW).ready_for_assignments is True


def test_a_type_that_needs_no_skill_does_not_make_the_setup_ready() -> None:
    for needs in ((), LIKES_PUMPS):
        status = check_setup(replace(COMPLETE, asset_types=[needs]), now=NOW)
        assert status.ready_for_assignments is False
        assert IssueCode.ASSET_TYPE_NO_SKILLS in _codes(status)


def test_a_busy_or_absent_technician_is_still_ready() -> None:
    """This is about the setup, not about today."""
    away = Period(datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 31, tzinfo=UTC))
    technician = replace(TECHNICIAN, time_off=(away,), open_jobs=5)
    status = check_setup(replace(COMPLETE, technicians=[technician]), now=NOW)
    assert status.ready_for_assignments is True


def test_people_who_wait_are_counted_by_what_they_wait_for() -> None:
    waiting = {
        InvitationState.NOT_INVITED: 2,
        InvitationState.PENDING_SEND: 1,
        InvitationState.SENT: 7,
        InvitationState.EXPIRED: 3,
        InvitationState.FAILED: 4,
    }
    issues = check_setup(replace(COMPLETE, waiting_people=waiting), now=NOW).issues
    assert {issue.code: issue.count for issue in issues} == {
        IssueCode.INVITES_NOT_SENT: 3,
        IssueCode.INVITATION_FAILED: 4,
        IssueCode.INVITATION_EXPIRED: 3,
    }


def test_at_work_means_inside_the_hours_and_not_away() -> None:
    utc = ZoneInfo("UTC")
    night = [WorkShift(1, time(22), time(0)), WorkShift(2, time(0), time(6))]
    tuesday_morning = datetime(2026, 12, 15, 5, tzinfo=UTC)
    away = Period(datetime(2026, 12, 15, tzinfo=UTC), datetime(2026, 12, 16, tzinfo=UTC))

    assert is_at_work(night, utc, [], tuesday_morning)
    assert not is_at_work(night, utc, [away], tuesday_morning)
    assert not is_at_work(night, utc, [], NOW)
    # 05:00 in London is 10:00 in Karachi.
    assert not is_at_work(night, ZoneInfo("Asia/Karachi"), [], tuesday_morning)
