"""Rules about work orders that need no database."""

from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from app.common.exceptions import InvalidInputError
from app.domain.lifecycle import WORK_ORDER_RULES, Condition, Operation, Party, is_allowed
from app.domain.work_orders.enums import WorkOrderStatus, WorkUpdateType

MAX_DESCRIPTION = 4000
MAX_BLOCKER = 1000
MAX_UNIT = 20
MAX_DIGITS = 30
# The clock of a phone may be a little ahead of ours.
_CLOCK_DIFFERENCE = timedelta(minutes=5)

CLOSED_WORK = frozenset({WorkOrderStatus.COMPLETED, WorkOrderStatus.CANCELLED})
# While the technician works. Updates are added then, not before the start or after the report.
WORK_UNDER_WAY = frozenset(
    {WorkOrderStatus.IN_PROGRESS, WorkOrderStatus.AWAITING_COMPLETION_DETAILS}
)

# From the assignment on: also a technician who cannot even start needs help.
CAN_BE_BLOCKED = WORK_UNDER_WAY | {WorkOrderStatus.ASSIGNED}


class WorkOrderAction(StrEnum):
    # For the technician who is responsible now.
    START = "start"
    ADD_UPDATE = "add_update"
    # Photos and files for the job. The report and answers take them too.
    ADD_FILES = "add_files"
    SUBMIT_COMPLETION = "submit_completion"
    REPORT_BLOCKER = "report_blocker"
    END_BLOCKER = "end_blocker"
    # For admins.
    RELEASE = "release"
    EDIT_REQUIRED_SKILLS = "edit_required_skills"


def technician_actions(
    status: WorkOrderStatus, *, is_blocked: bool = False
) -> list[WorkOrderAction]:
    """Only for the technician who is responsible now. The use cases check again. A blocker
    takes nothing away: it is no status, and the technician may work on what is possible."""

    def allowed(
        target: WorkOrderStatus, operation: Operation, conditions: tuple[Condition, ...] = ()
    ) -> bool:
        return is_allowed(
            WORK_ORDER_RULES,
            status,
            target,
            operation=operation,
            party=Party.TECHNICIAN,
            conditions=conditions,
        )

    actions = []
    if allowed(WorkOrderStatus.IN_PROGRESS, Operation.START_WORK):
        actions.append(WorkOrderAction.START)
    if status in WORK_UNDER_WAY:
        actions += [WorkOrderAction.ADD_UPDATE, WorkOrderAction.ADD_FILES]
    if allowed(
        WorkOrderStatus.PENDING_REPORT_REVIEW,
        Operation.SUBMIT_COMPLETION,
        (Condition.COMPLETION_COMPLETE,),
    ):
        actions.append(WorkOrderAction.SUBMIT_COMPLETION)
    if is_blocked:
        actions.append(WorkOrderAction.END_BLOCKER)
    elif status in CAN_BE_BLOCKED:
        actions.append(WorkOrderAction.REPORT_BLOCKER)
    return actions


def admin_actions(status: WorkOrderStatus, *, not_fixed: bool) -> list[WorkOrderAction]:
    """``not_fixed``: the outcome of the report that waits for review."""
    can_release = is_allowed(
        WORK_ORDER_RULES,
        status,
        WorkOrderStatus.CREATED,
        operation=Operation.RELEASE_ASSIGNMENT,
        party=Party.ADMIN,
        conditions=(Condition.OUTCOME_NOT_FIXED,) if not_fixed else (),
    )
    return [WorkOrderAction.RELEASE] if can_release else []


def can_edit_required_skills(status: WorkOrderStatus) -> bool:
    """Until a technician is assigned. After that the list says why they were chosen."""
    return status is WorkOrderStatus.CREATED


def check_blocker(description: str) -> str:
    """The cleaned text. A reason alone does not tell an admin what to do."""
    description = description.strip()
    if not description or len(description) > MAX_BLOCKER:
        raise InvalidInputError(
            "Say what is in the way." if not description else "This text is too long.",
            details={"field": "description"},
        )
    return description


def check_update(
    update_type: WorkUpdateType,
    description: str,
    value: Decimal | None,
    unit: str | None,
    observed_at: datetime | None,
    *,
    now: datetime,
) -> tuple[str, str | None]:
    """The cleaned description and unit. The measured value is never changed or converted."""
    description, unit = description.strip(), (unit or "").strip() or None
    if not description or len(description) > MAX_DESCRIPTION:
        raise InvalidInputError(
            "A description is required." if not description else "The description is too long.",
            details={"field": "description"},
        )
    if update_type is WorkUpdateType.MEASUREMENT:
        if value is None or unit is None:
            raise InvalidInputError(
                "A measurement needs a value and a unit.",
                details={"field": "value" if value is None else "unit"},
            )
        if not value.is_finite() or len(f"{value:f}") > MAX_DIGITS or len(unit) > MAX_UNIT:
            raise InvalidInputError("This measurement is not valid.", details={"field": "value"})
    elif value is not None or unit is not None:
        raise InvalidInputError(
            "Only a measurement has a value and a unit.", details={"field": "update_type"}
        )
    if observed_at is not None:
        if observed_at.tzinfo is None:
            raise InvalidInputError("Times need a time zone.", details={"field": "observed_at"})
        if observed_at > now + _CLOCK_DIFFERENCE:
            raise InvalidInputError("This time is in the future.", details={"field": "observed_at"})
    return description, unit
