"""Every allowed status change of a complaint and what belongs to it (Doc 03 §4.6, ADR 0006).

The tables here are the same as in Doc 03 §4.6, and a test compares the two. A change that is
not listed is refused. Nothing else in the code decides whether a status change is allowed.
"""

from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum

from app.common.exceptions import InvalidTransitionError
from app.domain.approvals.enums import ApprovalStatus, ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.work_orders.enums import AssignmentStatus, WorkOrderStatus


class Party(StrEnum):
    """In which role someone acts. A person with two roles acts in one of them at a time."""

    CUSTOMER = "customer"
    TECHNICIAN = "technician"
    ADMIN = "admin"
    WORKFLOW = "workflow"
    SYSTEM = "system"


class Operation(StrEnum):
    """The use cases that change a status."""

    CREATE_COMPLAINT = "CreateComplaint"
    APPROVE_COMPLAINT = "ApproveComplaint"
    REJECT_COMPLAINT = "RejectComplaint"
    REQUEST_COMPLAINT_CHANGES = "RequestComplaintChanges"
    SUBMIT_INFORMATION_RESPONSE = "SubmitInformationResponse"
    CANCEL_INFORMATION_REQUEST = "CancelInformationRequest"
    CREATE_WORK_ORDER = "CreateWorkOrder"
    PREPARE_ASSIGNMENT_REVIEW = "PrepareAssignmentReview"
    APPROVE_ASSIGNMENT = "ApproveAssignment"
    REJECT_ASSIGNMENT = "RejectAssignment"
    RELEASE_ASSIGNMENT = "ReleaseAssignment"
    START_WORK = "StartWork"
    SUBMIT_COMPLETION = "SubmitCompletion"
    REQUEST_REPORT_CHANGES = "RequestReportChanges"
    ACCEPT_REPORT = "AcceptReport"
    FINALIZE_WORK_ORDER = "FinalizeWorkOrder"
    CONFIRM_RESOLUTION = "ConfirmResolution"
    COMPLETE_COMPLAINT_BY_TIMEOUT = "CompleteComplaintByTimeout"
    REOPEN_COMPLAINT = "ReopenComplaint"
    CANCEL_COMPLAINT = "CancelComplaint"
    MARK_COMPLAINT_DUPLICATE = "MarkComplaintDuplicate"
    DECIDE_CANCELLATION = "DecideCancellation"
    PROPOSE_ASSIGNMENT = "ProposeAssignment"  # Phase 7


class Condition(StrEnum):
    """A fact that some changes also need. The use case passes the facts that are true."""

    INITIAL_REVIEW = "initial review"
    REOPEN_REVIEW = "reopen review"
    OUTCOME_FIXED = "outcome fixed"
    OUTCOME_NOT_FIXED = "outcome not_fixed"
    COMPLETION_COMPLETE = "complete"
    COMPLETION_INCOMPLETE = "incomplete"
    WORK_NOT_STARTED = "work not started"
    INSIDE_REOPEN_WINDOW = "inside the window"


@dataclass(frozen=True, slots=True)
class Rule[StatusT: StrEnum]:
    # Empty: the record is new.
    sources: frozenset[StatusT]
    target: StatusT
    operations: frozenset[Operation]
    parties: frozenset[Party]
    condition: Condition | None = None


def _rule[StatusT: StrEnum](
    sources: Collection[StatusT],
    target: StatusT,
    operations: Operation | Collection[Operation],
    parties: Party | Collection[Party],
    condition: Condition | None = None,
) -> Rule[StatusT]:
    return Rule(
        frozenset(sources),
        target,
        frozenset([operations] if isinstance(operations, Operation) else operations),
        frozenset([parties] if isinstance(parties, Party) else parties),
        condition,
    )


_C = ComplaintStatus
_O = Operation

BEFORE_WORK = frozenset(
    {
        _C.PENDING_ADMIN_REVIEW,
        _C.AWAITING_CUSTOMER_INFO,
        _C.APPROVED,
        _C.INVESTIGATION_IN_PROGRESS,
        _C.PENDING_ASSIGNMENT_APPROVAL,
        _C.ASSIGNED,
    }
)
DURING_WORK = frozenset({_C.IN_PROGRESS, _C.AWAITING_COMPLETION_DETAILS})
FINISHED = frozenset({_C.REJECTED, _C.COMPLETED, _C.CANCELLED})
# For queries that look for them: "one of these" can use an index, and "none of those" cannot.
UNFINISHED = frozenset(_C) - FINISHED

COMPLAINT_RULES: tuple[Rule[ComplaintStatus], ...] = (
    _rule([], _C.PENDING_ADMIN_REVIEW, _O.CREATE_COMPLAINT, Party.CUSTOMER),
    _rule([_C.PENDING_ADMIN_REVIEW], _C.APPROVED, _O.APPROVE_COMPLAINT, Party.ADMIN),
    _rule(
        [_C.PENDING_ADMIN_REVIEW],
        _C.REJECTED,
        _O.REJECT_COMPLAINT,
        Party.ADMIN,
        Condition.INITIAL_REVIEW,
    ),
    _rule(
        [_C.PENDING_ADMIN_REVIEW],
        _C.COMPLETED,
        _O.REJECT_COMPLAINT,
        Party.ADMIN,
        Condition.REOPEN_REVIEW,
    ),
    _rule(
        [_C.PENDING_ADMIN_REVIEW],
        _C.AWAITING_CUSTOMER_INFO,
        _O.REQUEST_COMPLAINT_CHANGES,
        Party.ADMIN,
    ),
    _rule(
        [_C.AWAITING_CUSTOMER_INFO],
        _C.PENDING_ADMIN_REVIEW,
        _O.SUBMIT_INFORMATION_RESPONSE,
        Party.CUSTOMER,
    ),
    _rule(
        [_C.AWAITING_CUSTOMER_INFO],
        _C.PENDING_ADMIN_REVIEW,
        _O.CANCEL_INFORMATION_REQUEST,
        Party.ADMIN,
    ),
    _rule([_C.APPROVED], _C.INVESTIGATION_IN_PROGRESS, _O.CREATE_WORK_ORDER, Party.WORKFLOW),
    _rule(
        [_C.INVESTIGATION_IN_PROGRESS],
        _C.PENDING_ASSIGNMENT_APPROVAL,
        _O.PREPARE_ASSIGNMENT_REVIEW,
        Party.WORKFLOW,
    ),
    _rule([_C.PENDING_ASSIGNMENT_APPROVAL], _C.ASSIGNED, _O.APPROVE_ASSIGNMENT, Party.ADMIN),
    _rule(
        [_C.PENDING_ASSIGNMENT_APPROVAL],
        _C.INVESTIGATION_IN_PROGRESS,
        _O.REJECT_ASSIGNMENT,
        Party.ADMIN,
    ),
    _rule([_C.ASSIGNED], _C.IN_PROGRESS, _O.START_WORK, Party.TECHNICIAN),
    _rule(
        [_C.IN_PROGRESS],
        _C.AWAITING_COMPLETION_DETAILS,
        _O.SUBMIT_COMPLETION,
        Party.TECHNICIAN,
        Condition.COMPLETION_INCOMPLETE,
    ),
    _rule(
        DURING_WORK,
        _C.PENDING_REPORT_REVIEW,
        _O.SUBMIT_COMPLETION,
        Party.TECHNICIAN,
        Condition.COMPLETION_COMPLETE,
    ),
    _rule(
        [_C.ASSIGNED, *DURING_WORK],
        _C.INVESTIGATION_IN_PROGRESS,
        _O.RELEASE_ASSIGNMENT,
        Party.ADMIN,
    ),
    _rule(
        [_C.PENDING_REPORT_REVIEW],
        _C.INVESTIGATION_IN_PROGRESS,
        _O.RELEASE_ASSIGNMENT,
        Party.ADMIN,
        Condition.OUTCOME_NOT_FIXED,
    ),
    _rule([_C.PENDING_REPORT_REVIEW], _C.IN_PROGRESS, _O.REQUEST_REPORT_CHANGES, Party.ADMIN),
    _rule(
        [_C.PENDING_REPORT_REVIEW],
        _C.AWAITING_CUSTOMER_CONFIRMATION,
        _O.FINALIZE_WORK_ORDER,
        Party.WORKFLOW,
        Condition.OUTCOME_FIXED,
    ),
    _rule(
        [_C.AWAITING_CUSTOMER_CONFIRMATION],
        _C.COMPLETED,
        _O.CONFIRM_RESOLUTION,
        Party.CUSTOMER,
    ),
    _rule(
        [_C.AWAITING_CUSTOMER_CONFIRMATION],
        _C.COMPLETED,
        _O.COMPLETE_COMPLAINT_BY_TIMEOUT,
        Party.SYSTEM,
    ),
    _rule(
        [_C.AWAITING_CUSTOMER_CONFIRMATION],
        _C.PENDING_ADMIN_REVIEW,
        _O.REOPEN_COMPLAINT,
        Party.CUSTOMER,
    ),
    _rule(
        [_C.COMPLETED],
        _C.PENDING_ADMIN_REVIEW,
        _O.REOPEN_COMPLAINT,
        Party.CUSTOMER,
        Condition.INSIDE_REOPEN_WINDOW,
    ),
    _rule(
        BEFORE_WORK,
        _C.CANCELLED,
        _O.CANCEL_COMPLAINT,
        Party.CUSTOMER,
        Condition.WORK_NOT_STARTED,
    ),
    _rule(
        BEFORE_WORK | DURING_WORK,
        _C.CANCELLED,
        [_O.CANCEL_COMPLAINT, _O.MARK_COMPLAINT_DUPLICATE, _O.DECIDE_CANCELLATION],
        Party.ADMIN,
    ),
)

_W = WorkOrderStatus
_CANCEL = (_O.CANCEL_COMPLAINT, _O.MARK_COMPLAINT_DUPLICATE, _O.DECIDE_CANCELLATION)
_CANCELLING = (Party.CUSTOMER, Party.ADMIN)

WORK_ORDER_RULES: tuple[Rule[WorkOrderStatus], ...] = (
    _rule([], _W.CREATED, _O.CREATE_WORK_ORDER, Party.WORKFLOW),
    _rule([_W.CREATED], _W.ASSIGNED, _O.APPROVE_ASSIGNMENT, Party.ADMIN),
    _rule([_W.ASSIGNED], _W.IN_PROGRESS, _O.START_WORK, Party.TECHNICIAN),
    _rule(
        [_W.IN_PROGRESS],
        _W.AWAITING_COMPLETION_DETAILS,
        _O.SUBMIT_COMPLETION,
        Party.TECHNICIAN,
        Condition.COMPLETION_INCOMPLETE,
    ),
    _rule(
        [_W.IN_PROGRESS, _W.AWAITING_COMPLETION_DETAILS],
        _W.PENDING_REPORT_REVIEW,
        _O.SUBMIT_COMPLETION,
        Party.TECHNICIAN,
        Condition.COMPLETION_COMPLETE,
    ),
    _rule(
        [_W.ASSIGNED, _W.IN_PROGRESS, _W.AWAITING_COMPLETION_DETAILS],
        _W.CREATED,
        _O.RELEASE_ASSIGNMENT,
        Party.ADMIN,
    ),
    _rule(
        [_W.PENDING_REPORT_REVIEW],
        _W.CREATED,
        _O.RELEASE_ASSIGNMENT,
        Party.ADMIN,
        Condition.OUTCOME_NOT_FIXED,
    ),
    _rule([_W.PENDING_REPORT_REVIEW], _W.IN_PROGRESS, _O.REQUEST_REPORT_CHANGES, Party.ADMIN),
    _rule(
        [_W.PENDING_REPORT_REVIEW],
        _W.COMPLETED,
        _O.FINALIZE_WORK_ORDER,
        Party.WORKFLOW,
        Condition.OUTCOME_FIXED,
    ),
    # The complaint decides whether a cancellation is allowed. The rest follows it.
    _rule(
        [_W.CREATED, _W.ASSIGNED, _W.IN_PROGRESS, _W.AWAITING_COMPLETION_DETAILS],
        _W.CANCELLED,
        _CANCEL,
        _CANCELLING,
    ),
)

_A = AssignmentStatus

ASSIGNMENT_RULES: tuple[Rule[AssignmentStatus], ...] = (
    _rule([], _A.APPROVED, _O.APPROVE_ASSIGNMENT, Party.ADMIN),
    _rule([_A.APPROVED], _A.ACTIVE, _O.START_WORK, Party.TECHNICIAN),
    _rule([_A.ACTIVE], _A.COMPLETED, _O.FINALIZE_WORK_ORDER, Party.WORKFLOW),
    _rule([_A.APPROVED, _A.ACTIVE], _A.CANCELLED, _O.RELEASE_ASSIGNMENT, Party.ADMIN),
    _rule([_A.APPROVED, _A.ACTIVE], _A.CANCELLED, _CANCEL, _CANCELLING),
    _rule([], _A.PROPOSED, _O.PROPOSE_ASSIGNMENT, Party.WORKFLOW),
    _rule([_A.PROPOSED], _A.PENDING_APPROVAL, _O.PREPARE_ASSIGNMENT_REVIEW, Party.WORKFLOW),
    _rule([_A.PENDING_APPROVAL], _A.APPROVED, _O.APPROVE_ASSIGNMENT, Party.ADMIN),
    _rule([_A.PENDING_APPROVAL], _A.REJECTED, _O.REJECT_ASSIGNMENT, Party.ADMIN),
    _rule([_A.PROPOSED, _A.PENDING_APPROVAL], _A.CANCELLED, _CANCEL, _CANCELLING),
)

_R = ApprovalStatus
_PENDING = (_R.PENDING,)

# One set of rules per kind of review, because they do not allow the same answers.
REVIEW_RULES: dict[ApprovalType, tuple[Rule[ApprovalStatus], ...]] = {
    ApprovalType.COMPLAINT_REVIEW: (
        _rule(
            [],
            _R.PENDING,
            [
                _O.CREATE_COMPLAINT,
                _O.SUBMIT_INFORMATION_RESPONSE,
                _O.REOPEN_COMPLAINT,
            ],
            Party.CUSTOMER,
        ),
        _rule([], _R.PENDING, _O.CANCEL_INFORMATION_REQUEST, Party.ADMIN),
        _rule(_PENDING, _R.APPROVED, _O.APPROVE_COMPLAINT, Party.ADMIN),
        _rule(_PENDING, _R.REJECTED, _O.REJECT_COMPLAINT, Party.ADMIN),
        _rule(_PENDING, _R.CHANGES_REQUESTED, _O.REQUEST_COMPLAINT_CHANGES, Party.ADMIN),
        _rule(_PENDING, _R.CANCELLED, _CANCEL, _CANCELLING),
    ),
    ApprovalType.ASSIGNMENT_REVIEW: (
        _rule([], _R.PENDING, _O.PREPARE_ASSIGNMENT_REVIEW, Party.WORKFLOW),
        _rule(_PENDING, _R.APPROVED, _O.APPROVE_ASSIGNMENT, Party.ADMIN),
        _rule(_PENDING, _R.REJECTED, _O.REJECT_ASSIGNMENT, Party.ADMIN),
        _rule(_PENDING, _R.CANCELLED, _CANCEL, _CANCELLING),
    ),
    ApprovalType.REPORT_REVIEW: (
        _rule([], _R.PENDING, _O.SUBMIT_COMPLETION, Party.TECHNICIAN),
        _rule(_PENDING, _R.APPROVED, _O.ACCEPT_REPORT, Party.ADMIN, Condition.OUTCOME_FIXED),
        _rule(_PENDING, _R.CHANGES_REQUESTED, _O.REQUEST_REPORT_CHANGES, Party.ADMIN),
        _rule(
            _PENDING,
            _R.CANCELLED,
            _O.RELEASE_ASSIGNMENT,
            Party.ADMIN,
            Condition.OUTCOME_NOT_FIXED,
        ),
    ),
    ApprovalType.CANCELLATION_REQUEST: (
        _rule([], _R.PENDING, _O.CANCEL_COMPLAINT, Party.CUSTOMER),
        _rule(_PENDING, _R.APPROVED, _O.DECIDE_CANCELLATION, Party.ADMIN),
        _rule(_PENDING, _R.REJECTED, _O.DECIDE_CANCELLATION, Party.ADMIN),
        # The work is finished, so there is nothing left to cancel.
        _rule(
            _PENDING,
            _R.CANCELLED,
            _O.SUBMIT_COMPLETION,
            Party.TECHNICIAN,
            Condition.OUTCOME_FIXED,
        ),
        # An admin cancels the complaint without answering the request.
        _rule(
            _PENDING,
            _R.CANCELLED,
            [_O.CANCEL_COMPLAINT, _O.MARK_COMPLAINT_DUPLICATE],
            Party.ADMIN,
        ),
    ),
}


def is_allowed[StatusT: StrEnum](
    rules: Collection[Rule[StatusT]],
    current: StatusT | None,
    target: StatusT,
    *,
    operation: Operation,
    party: Party,
    conditions: Collection[Condition] = (),
) -> bool:
    """``current`` is None for a new record."""
    return any(
        rule.target is target
        and (current in rule.sources if current is not None else not rule.sources)
        and operation in rule.operations
        and party in rule.parties
        and (rule.condition is None or rule.condition in conditions)
        for rule in rules
    )


def check_transition[StatusT: StrEnum](
    rules: Collection[Rule[StatusT]],
    current: StatusT | None,
    target: StatusT,
    *,
    operation: Operation,
    party: Party,
    conditions: Collection[Condition] = (),
    error: type[InvalidTransitionError] = InvalidTransitionError,
) -> None:
    if not is_allowed(
        rules, current, target, operation=operation, party=party, conditions=conditions
    ):
        raise error(details={} if current is None else {"current_status": current})
