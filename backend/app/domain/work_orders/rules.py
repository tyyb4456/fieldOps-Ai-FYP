"""Rules about work orders that need no database."""

from datetime import datetime, timedelta
from decimal import Decimal

from app.common.exceptions import InvalidInputError
from app.domain.work_orders.enums import WorkOrderStatus, WorkUpdateType

MAX_DESCRIPTION = 4000
MAX_UNIT = 20
MAX_DIGITS = 30
# The clock of a phone may be a little ahead of ours.
_CLOCK_DIFFERENCE = timedelta(minutes=5)

CLOSED_WORK = frozenset({WorkOrderStatus.COMPLETED, WorkOrderStatus.CANCELLED})
# While the technician works. Updates are added then, not before the start or after the report.
WORK_UNDER_WAY = frozenset(
    {WorkOrderStatus.IN_PROGRESS, WorkOrderStatus.AWAITING_COMPLETION_DETAILS}
)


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
