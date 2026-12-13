"""Who may do a job (Doc 02 §2.29). Deterministic: no model takes part.

Every technician is assessed and gets reasons, so that an admin can see why nobody, or not a
certain person, is on the list. The same rules run for the list and again when an assignment
is saved.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID
from zoneinfo import ZoneInfo

from app.domain.assets.enums import SkillRequirement
from app.domain.technicians.availability import Period, WorkShift, next_free_time, works_during
from app.domain.technicians.enums import Proficiency


class Ineligibility(StrEnum):
    TECHNICIAN_INACTIVE = "technician_inactive"
    ACCOUNT_NOT_ACTIVE = "account_not_active"  # Not signed in yet, or switched off.
    MISSING_SKILL = "missing_skill"
    EXPIRED_SKILL = "expired_skill"
    REGION_NOT_COVERED = "region_not_covered"
    NO_WORK_HOURS = "no_work_hours"
    OUTSIDE_WORK_HOURS = "outside_work_hours"
    ON_TIME_OFF = "on_time_off"
    JOB_CAP_REACHED = "job_cap_reached"
    EXCLUDED = "excluded"


class TechnicianWarning(StrEnum):
    NO_WORK_HOURS = "no_work_hours"
    NO_REGIONS = "no_regions"


class RequirementWarning(StrEnum):
    """About the job, not about one technician."""

    # Anyone looks suitable then, so an admin must be told.
    NO_REQUIRED_SKILLS = "no_required_skills"
    NO_REGION = "no_region"


@dataclass(frozen=True, slots=True)
class JobSkill:
    skill_id: UUID
    code: str
    requirement: SkillRequirement


@dataclass(frozen=True, slots=True, kw_only=True)
class JobRequirements:
    skills: tuple[JobSkill, ...] = ()
    # The region of the asset. None means that regions are not checked.
    region_id: UUID | None = None
    # When the work is planned. None means "now".
    window: Period | None = None
    excluded_technician_ids: frozenset[UUID] = frozenset()


@dataclass(frozen=True, slots=True)
class HeldSkill:
    skill_id: UUID
    code: str
    proficiency: Proficiency
    valid_until: date | None  # The last day on which it counts.


@dataclass(frozen=True, slots=True, kw_only=True)
class TechnicianFacts:
    technician_id: UUID
    name: str
    profile_is_active: bool
    # The person and their membership in this organization.
    account_is_active: bool
    time_zone: str
    skills: tuple[HeldSkill, ...] = ()
    region_ids: frozenset[UUID] = frozenset()
    shifts: tuple[WorkShift, ...] = ()
    time_off: tuple[Period, ...] = ()
    open_jobs: int = 0
    max_active_jobs: int | None = None  # None: no cap.


@dataclass(frozen=True, slots=True, kw_only=True)
class Assessment:
    technician_id: UUID
    name: str
    reasons: tuple[Ineligibility, ...]
    # Codes of the skills that are missing or expired.
    missing_skills: tuple[str, ...]
    expired_skills: tuple[str, ...]
    matched_skills: tuple[HeldSkill, ...]
    preferred_skills: tuple[HeldSkill, ...]
    region_matches: bool | None  # None: the job has no region.
    open_jobs: int
    max_active_jobs: int | None
    next_available_start: datetime | None
    warnings: tuple[TechnicianWarning, ...]

    @property
    def is_eligible(self) -> bool:
        return not self.reasons


@dataclass(frozen=True, slots=True, kw_only=True)
class EligibilityResult:
    eligible: tuple[Assessment, ...]
    not_eligible: tuple[Assessment, ...]
    warnings: tuple[RequirementWarning, ...] = field(default=())


def assess(facts: TechnicianFacts, job: JobRequirements, *, now: datetime) -> Assessment:
    zone = ZoneInfo(facts.time_zone)
    reasons: list[Ineligibility] = []

    if job.excluded_technician_ids and facts.technician_id in job.excluded_technician_ids:
        reasons.append(Ineligibility.EXCLUDED)
    if not facts.profile_is_active:
        reasons.append(Ineligibility.TECHNICIAN_INACTIVE)
    if not facts.account_is_active:
        reasons.append(Ineligibility.ACCOUNT_NOT_ACTIVE)

    # A skill must still be valid when the job ends, on the technician's own calendar.
    work_day = (job.window.end if job.window else now).astimezone(zone).date()
    held = {skill.skill_id: skill for skill in facts.skills}
    missing: list[str] = []
    expired: list[str] = []
    matched: list[HeldSkill] = []
    preferred: list[HeldSkill] = []
    for wanted in job.skills:
        skill = held.get(wanted.skill_id)
        valid = skill is not None and (skill.valid_until is None or skill.valid_until >= work_day)
        if wanted.requirement is SkillRequirement.PREFERRED:
            if skill is not None and valid:
                preferred.append(skill)
        elif skill is None:
            missing.append(wanted.code)
        elif not valid:
            expired.append(wanted.code)
        else:
            matched.append(skill)
    if missing:
        reasons.append(Ineligibility.MISSING_SKILL)
    if expired:
        reasons.append(Ineligibility.EXPIRED_SKILL)

    region_matches = None if job.region_id is None else job.region_id in facts.region_ids
    if region_matches is False:
        reasons.append(Ineligibility.REGION_NOT_COVERED)

    if not facts.shifts:
        reasons.append(Ineligibility.NO_WORK_HOURS)
    elif job.window is not None and not works_during(facts.shifts, zone, job.window):
        reasons.append(Ineligibility.OUTSIDE_WORK_HOURS)
    # For planned work only that time counts: someone on leave today can take a job next week.
    if any(
        absence.contains(now) if job.window is None else absence.overlaps(job.window)
        for absence in facts.time_off
    ):
        reasons.append(Ineligibility.ON_TIME_OFF)

    if facts.max_active_jobs is not None and facts.open_jobs >= facts.max_active_jobs:
        reasons.append(Ineligibility.JOB_CAP_REACHED)

    warnings: list[TechnicianWarning] = []
    if not facts.shifts:
        warnings.append(TechnicianWarning.NO_WORK_HOURS)
    if not facts.region_ids:
        warnings.append(TechnicianWarning.NO_REGIONS)

    return Assessment(
        technician_id=facts.technician_id,
        name=facts.name,
        reasons=tuple(reasons),
        missing_skills=tuple(missing),
        expired_skills=tuple(expired),
        matched_skills=tuple(matched),
        preferred_skills=tuple(preferred),
        region_matches=region_matches,
        open_jobs=facts.open_jobs,
        max_active_jobs=facts.max_active_jobs,
        next_available_start=next_free_time(facts.shifts, zone, facts.time_off, now),
        warnings=tuple(warnings),
    )


def find_eligible(
    technicians: Iterable[TechnicianFacts], job: JobRequirements, *, now: datetime
) -> EligibilityResult:
    """Sorted by name. Ranking is a later step (Doc 06 §5.3), and so is the admin's choice."""
    assessed: Sequence[Assessment] = sorted(
        (assess(facts, job, now=now) for facts in technicians),
        key=lambda assessment: (assessment.name.casefold(), assessment.technician_id),
    )
    warnings: list[RequirementWarning] = []
    if not any(skill.requirement is SkillRequirement.REQUIRED for skill in job.skills):
        warnings.append(RequirementWarning.NO_REQUIRED_SKILLS)
    if job.region_id is None:
        warnings.append(RequirementWarning.NO_REGION)
    return EligibilityResult(
        eligible=tuple(a for a in assessed if a.is_eligible),
        not_eligible=tuple(a for a in assessed if not a.is_eligible),
        warnings=tuple(warnings),
    )
