"""Is there enough setup data to assign a job, and what is missing (Doc 09 §26.7).

This only informs. It never blocks an action.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.assets.enums import SkillRequirement
from app.domain.setup.enums import CustomerGap, InvitationState, SetupWarning
from app.domain.technicians.eligibility import (
    Ineligibility,
    JobRequirements,
    JobSkill,
    TechnicianFacts,
    assess,
)

# How early an admin hears that a skill will expire.
SKILL_EXPIRY_NOTICE = timedelta(days=30)
# These pass by themselves, so they say nothing about the setup.
_TEMPORARY = frozenset({Ineligibility.ON_TIME_OFF, Ineligibility.JOB_CAP_REACHED})


class IssueSeverity(StrEnum):
    BLOCKER = "blocker"
    WARNING = "warning"


class SetupScreen(StrEnum):
    """Where an admin can fix it. The frontend knows the address of each screen."""

    SKILLS = "skills"
    ASSET_TYPES = "asset_types"
    TECHNICIANS = "technicians"
    CUSTOMERS = "customers"
    INVITATIONS = "invitations"
    EMAILS = "emails"


class IssueCode(StrEnum):
    """In the order in which an admin should deal with them."""

    NO_SKILLS_DEFINED = "NO_SKILLS_DEFINED"
    NO_ASSET_TYPES = "NO_ASSET_TYPES"
    NO_TECHNICIANS = "NO_TECHNICIANS"
    NO_TECHNICIAN_READY = "NO_TECHNICIAN_READY"
    ASSET_TYPE_NO_SKILLS = "ASSET_TYPE_NO_SKILLS"
    TECHNICIAN_NO_SKILLS = "TECHNICIAN_NO_SKILLS"
    TECHNICIAN_NO_WORK_HOURS = "TECHNICIAN_NO_WORK_HOURS"
    TECHNICIAN_NO_REGIONS = "TECHNICIAN_NO_REGIONS"
    TECHNICIAN_SKILL_EXPIRING = "TECHNICIAN_SKILL_EXPIRING"
    NO_DEFAULT_CAPACITY = "NO_DEFAULT_CAPACITY"
    CUSTOMER_NO_CONTACTS = "CUSTOMER_NO_CONTACTS"
    CUSTOMER_NO_ASSETS = "CUSTOMER_NO_ASSETS"
    INVITES_NOT_SENT = "INVITES_NOT_SENT"
    INVITATION_FAILED = "INVITATION_FAILED"
    INVITATION_EXPIRED = "INVITATION_EXPIRED"
    EMAIL_FAILED = "EMAIL_FAILED"


_ABOUT: Mapping[IssueCode, tuple[IssueSeverity, SetupScreen, str]] = {
    IssueCode.NO_SKILLS_DEFINED: (
        IssueSeverity.BLOCKER,
        SetupScreen.SKILLS,
        "Add the skills that your jobs need.",
    ),
    IssueCode.NO_ASSET_TYPES: (
        IssueSeverity.BLOCKER,
        SetupScreen.ASSET_TYPES,
        "Add the types of equipment that you service.",
    ),
    IssueCode.NO_TECHNICIANS: (
        IssueSeverity.BLOCKER,
        SetupScreen.TECHNICIANS,
        "Add your technicians.",
    ),
    IssueCode.NO_TECHNICIAN_READY: (
        IssueSeverity.BLOCKER,
        SetupScreen.TECHNICIANS,
        "No technician who has signed in has the skills, work hours, and region for any type"
        " of equipment.",
    ),
    IssueCode.ASSET_TYPE_NO_SKILLS: (
        IssueSeverity.WARNING,
        SetupScreen.ASSET_TYPES,
        "Without a required skill, every technician looks suitable for this equipment.",
    ),
    IssueCode.TECHNICIAN_NO_SKILLS: (
        IssueSeverity.WARNING,
        SetupScreen.TECHNICIANS,
        "Technicians without skills get no jobs that need one.",
    ),
    IssueCode.TECHNICIAN_NO_WORK_HOURS: (
        IssueSeverity.WARNING,
        SetupScreen.TECHNICIANS,
        "Technicians without work hours get no jobs.",
    ),
    IssueCode.TECHNICIAN_NO_REGIONS: (
        IssueSeverity.WARNING,
        SetupScreen.TECHNICIANS,
        "Technicians without a region get no jobs on equipment that has one.",
    ),
    IssueCode.TECHNICIAN_SKILL_EXPIRING: (
        IssueSeverity.WARNING,
        SetupScreen.TECHNICIANS,
        f"A skill has expired, or expires within {SKILL_EXPIRY_NOTICE.days} days.",
    ),
    IssueCode.NO_DEFAULT_CAPACITY: (
        IssueSeverity.WARNING,
        SetupScreen.TECHNICIANS,
        "Without a job limit, technicians can get any number of jobs at the same time.",
    ),
    IssueCode.CUSTOMER_NO_CONTACTS: (
        IssueSeverity.WARNING,
        SetupScreen.CUSTOMERS,
        "Nobody can report a problem for these customers.",
    ),
    IssueCode.CUSTOMER_NO_ASSETS: (
        IssueSeverity.WARNING,
        SetupScreen.CUSTOMERS,
        "These customers have no equipment to choose when they report a problem.",
    ),
    IssueCode.INVITES_NOT_SENT: (
        IssueSeverity.WARNING,
        SetupScreen.INVITATIONS,
        "People cannot sign in before they are invited.",
    ),
    IssueCode.INVITATION_FAILED: (
        IssueSeverity.WARNING,
        SetupScreen.INVITATIONS,
        "These invitations could not be sent.",
    ),
    IssueCode.INVITATION_EXPIRED: (
        IssueSeverity.WARNING,
        SetupScreen.INVITATIONS,
        "These invitations were not used in time. Send them again.",
    ),
    IssueCode.EMAIL_FAILED: (
        IssueSeverity.WARNING,
        SetupScreen.EMAILS,
        "These emails about notifications could not be sent. The app itself shows everything.",
    ),
}


@dataclass(frozen=True, slots=True, kw_only=True)
class SetupCounts:
    """Switched-off records are not counted."""

    skills: int
    regions: int
    asset_types: int
    technicians: int
    customers: int
    contacts: int
    assets: int


@dataclass(frozen=True, slots=True, kw_only=True)
class SetupFacts:
    counts: SetupCounts
    technicians: Sequence[TechnicianFacts]
    # The skills of each asset type that is in use.
    asset_types: Sequence[tuple[JobSkill, ...]]
    technician_warnings: Mapping[SetupWarning, int]
    customer_gaps: Mapping[CustomerGap, int]
    # People who have not signed in yet.
    waiting_people: Mapping[InvitationState, int]
    # About notifications, not invitations.
    failed_emails: int


@dataclass(frozen=True, slots=True, kw_only=True)
class SetupIssue:
    code: IssueCode
    severity: IssueSeverity
    count: int
    hint: str
    screen: SetupScreen


@dataclass(frozen=True, slots=True, kw_only=True)
class SetupStatus:
    counts: SetupCounts
    ready_for_assignments: bool
    issues: Sequence[SetupIssue]


def _needs_a_skill(skills: Sequence[JobSkill]) -> bool:
    return any(skill.requirement is SkillRequirement.REQUIRED for skill in skills)


def _is_ready(facts: SetupFacts, now: datetime) -> bool:
    """Somebody who has signed in could get a job on at least one type of equipment.

    A type without a required skill does not count: everybody would fit it.
    """
    jobs = [JobRequirements(skills=needs) for needs in facts.asset_types if _needs_a_skill(needs)]
    return any(
        _TEMPORARY.issuperset(assess(technician, job, now=now).reasons)
        for technician in facts.technicians
        if technician.region_ids or not facts.counts.regions
        for job in jobs
    )


def check_setup(facts: SetupFacts, *, now: datetime) -> SetupStatus:
    counts = facts.counts
    warnings, gaps, waiting = facts.technician_warnings, facts.customer_gaps, facts.waiting_people
    ready = _is_ready(facts, now)
    # Without these three, the reason is clear already.
    has_the_basics = counts.skills and counts.asset_types and counts.technicians
    found = {
        IssueCode.NO_SKILLS_DEFINED: int(not counts.skills),
        IssueCode.NO_ASSET_TYPES: int(not counts.asset_types),
        IssueCode.NO_TECHNICIANS: int(not counts.technicians),
        IssueCode.NO_TECHNICIAN_READY: int(bool(has_the_basics) and not ready),
        IssueCode.ASSET_TYPE_NO_SKILLS: sum(not _needs_a_skill(n) for n in facts.asset_types),
        IssueCode.TECHNICIAN_NO_SKILLS: warnings.get(SetupWarning.NO_SKILLS, 0),
        IssueCode.TECHNICIAN_NO_WORK_HOURS: warnings.get(SetupWarning.NO_WORK_HOURS, 0),
        IssueCode.TECHNICIAN_NO_REGIONS: warnings.get(SetupWarning.NO_REGIONS, 0),
        IssueCode.TECHNICIAN_SKILL_EXPIRING: warnings.get(SetupWarning.SKILL_EXPIRING, 0),
        # Neither the organization nor the technician has a limit.
        IssueCode.NO_DEFAULT_CAPACITY: sum(
            technician.profile_is_active and technician.max_active_jobs is None
            for technician in facts.technicians
        ),
        IssueCode.CUSTOMER_NO_CONTACTS: gaps.get(CustomerGap.NO_CONTACTS, 0),
        IssueCode.CUSTOMER_NO_ASSETS: gaps.get(CustomerGap.NO_ASSETS, 0),
        IssueCode.INVITES_NOT_SENT: waiting.get(InvitationState.NOT_INVITED, 0)
        + waiting.get(InvitationState.PENDING_SEND, 0),
        IssueCode.INVITATION_FAILED: waiting.get(InvitationState.FAILED, 0),
        IssueCode.INVITATION_EXPIRED: waiting.get(InvitationState.EXPIRED, 0),
        IssueCode.EMAIL_FAILED: facts.failed_emails,
    }
    issues = []
    for code in IssueCode:
        if found[code]:
            severity, screen, hint = _ABOUT[code]
            issues.append(
                SetupIssue(
                    code=code, severity=severity, count=found[code], hint=hint, screen=screen
                )
            )
    return SetupStatus(counts=counts, ready_for_assignments=ready, issues=issues)
