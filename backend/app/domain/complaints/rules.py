"""Rules about one complaint that need no database (Doc 03 §4.18)."""

from collections.abc import Mapping
from datetime import datetime, timedelta
from enum import StrEnum

from app.common.exceptions import InvalidInputError
from app.domain.complaints.enums import ClosedBy, ComplaintStatus
from app.domain.lifecycle import BEFORE_WORK, DURING_WORK, FINISHED, Party

MAX_DESCRIPTION = 4000
MAX_SYMPTOMS = 20
MAX_NOTE = 4000
MAX_SYMPTOM_NAME = 64
MAX_SYMPTOM_VALUE = 500


class ComplaintAction(StrEnum):
    """Customers and admins have different names, because one person can be both."""

    ADD_NOTE = "add_note"
    # Photos and files for the complaint itself. Forms for notes, answers, and a reopening
    # take them too, whenever the form is offered.
    ADD_FILES = "add_files"
    CANCEL = "cancel"
    ASK_TO_CANCEL = "ask_to_cancel"
    CONFIRM_RESOLUTION = "confirm_resolution"
    REOPEN = "reopen"
    # It is too late to reopen it. A new complaint can follow it up.
    REPORT_AGAIN = "report_again"
    # For admins.
    UPDATE = "update"
    CANCEL_AS_ADMIN = "cancel_as_admin"
    MARK_DUPLICATE = "mark_duplicate"


class MatchReason(StrEnum):
    """Why an existing complaint may be the same problem."""

    OPEN = "open_same_asset"
    AWAITING_CONFIRMATION = "awaiting_confirmation_same_asset"
    RECENTLY_COMPLETED = "recently_completed_same_asset"


def check_description(description: str) -> str:
    cleaned = description.strip()
    if not cleaned:
        raise InvalidInputError("A description is required.", details={"field": "description"})
    if len(cleaned) > MAX_DESCRIPTION:
        raise InvalidInputError("The description is too long.", details={"field": "description"})
    return cleaned


def check_symptoms(symptoms: Mapping[str, object]) -> dict[str, object]:
    """Short facts such as an error code. Not a place for nested or long data."""
    usable = len(symptoms) <= MAX_SYMPTOMS and all(
        0 < len(name) <= MAX_SYMPTOM_NAME
        and isinstance(value, str | int | float | bool)
        and len(str(value)) <= MAX_SYMPTOM_VALUE
        for name, value in symptoms.items()
    )
    if not usable:
        raise InvalidInputError("The symptoms are not valid.", details={"field": "symptoms"})
    return dict(symptoms)


def check_note(body: str) -> str:
    cleaned = body.strip()
    if not cleaned:
        raise InvalidInputError("Write something first.", details={"field": "body"})
    if len(cleaned) > MAX_NOTE:
        raise InvalidInputError("The note is too long.", details={"field": "body"})
    return cleaned


def customer_cancellation(status: ComplaintStatus, *, work_started: bool) -> ComplaintAction | None:
    """Cancel at once, or ask an admin. Once work has started, always ask, also after a release
    (ADR 0006, decision 31). None: it is too late for both."""
    if status in DURING_WORK or (status in BEFORE_WORK and work_started):
        return ComplaintAction.ASK_TO_CANCEL
    return ComplaintAction.CANCEL if status in BEFORE_WORK else None


def reopen_deadline(
    status: ComplaintStatus,
    completed_at: datetime | None,
    closed_by: ClosedBy | None,
    *,
    window_days: int,
) -> datetime | None:
    """None when the complaint cannot be reopened at all, whatever the time."""
    if (
        status is not ComplaintStatus.COMPLETED
        or completed_at is None
        or closed_by is ClosedBy.ADMIN
    ):
        return None
    return completed_at + timedelta(days=window_days)


def allowed_actions(
    status: ComplaintStatus,
    party: Party,
    *,
    work_started: bool,
    reopen_until: datetime | None,
    now: datetime,
) -> list[ComplaintAction]:
    """What the app may offer. The use cases check again."""
    if party is Party.ADMIN:
        return _for_admin(status)
    if party is not Party.CUSTOMER:
        return []
    actions = []
    if status not in FINISHED:
        actions += [ComplaintAction.ADD_NOTE, ComplaintAction.ADD_FILES]
    cancellation = customer_cancellation(status, work_started=work_started)
    if cancellation is not None:
        actions.append(cancellation)
    if status is ComplaintStatus.AWAITING_CUSTOMER_CONFIRMATION:
        actions.append(ComplaintAction.CONFIRM_RESOLUTION)
    if reopen_until is not None and now <= reopen_until:
        actions.append(ComplaintAction.REOPEN)
    elif status is ComplaintStatus.COMPLETED:
        actions.append(ComplaintAction.REPORT_AGAIN)
    return actions


def _for_admin(status: ComplaintStatus) -> list[ComplaintAction]:
    actions = []
    if status not in FINISHED:
        actions.append(ComplaintAction.UPDATE)
    if status in BEFORE_WORK | DURING_WORK:
        actions += [ComplaintAction.CANCEL_AS_ADMIN, ComplaintAction.MARK_DUPLICATE]
    return actions


def match_reason(
    status: ComplaintStatus, completed_at: datetime | None, *, window_days: int, now: datetime
) -> MatchReason | None:
    """For another complaint of the same account about the same asset. None: not a duplicate."""
    if status is ComplaintStatus.AWAITING_CUSTOMER_CONFIRMATION:
        return MatchReason.AWAITING_CONFIRMATION
    if status is ComplaintStatus.COMPLETED:
        recent = completed_at is not None and now <= completed_at + timedelta(days=window_days)
        return MatchReason.RECENTLY_COMPLETED if recent else None
    return None if status in FINISHED else MatchReason.OPEN
