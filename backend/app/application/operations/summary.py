"""Numbers for the first screen of an admin (Doc 09 §25.1)."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar

from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.application.reviews.read import visible_types
from app.domain.approvals.enums import ApprovalType
from app.domain.complaints.enums import ComplaintStatus, Severity
from app.domain.lifecycle import FINISHED, UNFINISHED


@dataclass(frozen=True, slots=True, kw_only=True)
class OperationsSummary:
    # Every type that this admin decides, also with 0.
    pending_reviews: Mapping[ApprovalType, int]
    # Every status, also with 0.
    complaints: Mapping[ComplaintStatus, int]
    open_complaints: int
    open_safety_risks: int


class GetOperationsSummary:
    required_permission: ClassVar[Permission] = Permission.COMPLAINT_READ_ALL

    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext) -> OperationsSummary:
        actor.require(self.required_permission)
        with self._open_unit_of_work(actor) as uow:
            complaints = uow.lifecycle.count_by_status()
            safety_risks = uow.lifecycle.count_by_status(
                statuses=UNFINISHED, severity=Severity.SAFETY_RISK
            )
            reviews = uow.reviews.count_pending()
        types = visible_types(actor)
        return OperationsSummary(
            pending_reviews={kind: reviews.get(kind, 0) for kind in ApprovalType if kind in types},
            complaints={status: complaints.get(status, 0) for status in ComplaintStatus},
            open_complaints=_open(complaints),
            open_safety_risks=sum(safety_risks.values()),
        )


def _open(numbers: Mapping[ComplaintStatus, int]) -> int:
    return sum(number for status, number in numbers.items() if status not in FINISHED)
