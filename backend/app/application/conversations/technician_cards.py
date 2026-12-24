"""A technician reports a blocker, adds files, answers a question, or sends the report, on a card
in their chat (ADR 0013, Part C).

The assistant only prepares it. The click runs the use case of the page of the job
(``ReportBlocker``, ``submit_answer``, ``SubmitCompletion``) in the transaction of the card, with
the same permission, state and version checks, the same audit and the same outbox event. Files
never go through a card: the click opens the dialog of the page, which saves them, and then the
card only says so.

Every card remembers from what it was made (``basis``): whose assignment it was, and how much was
written down and reported. When that is not true any more, the card has ended. So a click never
sends a report without something that was written down since.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast
from uuid import UUID

from app.application.context import ActorContext
from app.application.conversations.action_ports import ActionRecord, NewAction
from app.application.conversations.change_cards import JobOnCard
from app.application.conversations.reports import SavedLine
from app.application.evidence.ports import EvidenceRecord
from app.application.evidence.upload import UploadJobFile
from app.application.information_requests.actions import is_addressee
from app.application.information_requests.answer import submit_answer
from app.application.information_requests.ports import InformationRequestRecord
from app.application.permissions import Permission
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.work_orders.blockers import ReportBlocker
from app.application.work_orders.ports import WorkOrderRecord
from app.application.work_orders.technician import SubmitCompletion, check_work_order_version
from app.common.exceptions import (
    AlreadyBlockedError,
    InformationRequestNotOpenError,
    PermissionDeniedError,
    WorkOrderStateError,
)
from app.domain.conversations.actions import ActionEffect, ActionKind, ActionStatus, EndReason
from app.domain.evidence.enums import FileUse
from app.domain.information_requests.enums import InformationRequestStatus, SubmittedVia
from app.domain.organizations.enums import Role
from app.domain.work_orders.completion import (
    REPORT_LABELS,
    CompletionContent,
    as_facts,
    content_of,
)
from app.domain.work_orders.enums import BlockerReason, WorkUpdateType
from app.domain.work_orders.rules import CAN_BE_BLOCKED, WORK_UNDER_WAY

_CHANGED = "Something was written down or reported on this job in the meantime."


def _no_new_unit_of_work(_: ActorContext) -> UnitOfWork:
    raise RuntimeError("a card runs in its own transaction")


_IN_THE_CARD: UnitOfWorkFactory = _no_new_unit_of_work


# --- What a card was made from --------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class Basis:
    assignment_id: str
    # What can be in a report. A note never is.
    entries: int
    reports: int


def basis_now(uow: UnitOfWork, work_order_id: UUID, assignment_id: UUID | str) -> Basis:
    updates = uow.work.updates(work_order_id)
    return Basis(
        assignment_id=str(assignment_id),
        entries=sum(one.update_type is not WorkUpdateType.NOTE for one in updates),
        reports=len(uow.work.submissions(work_order_id)),
    )


def as_content(basis: Basis) -> dict[str, object]:
    return {
        "assignment_id": basis.assignment_id,
        "entries": basis.entries,
        "reports": basis.reports,
    }


def _basis(content: Mapping[str, object]) -> Basis:
    saved = cast("Mapping[str, object]", content["basis"])
    return Basis(
        assignment_id=str(saved["assignment_id"]),
        entries=cast("int", saved["entries"]),
        reports=cast("int", saved["reports"]),
    )


# --- What a click does now ------------------------------------------------------------------


def _job(uow: UnitOfWork, action: NewAction) -> WorkOrderRecord:
    if action.work_order_id is None:
        raise RuntimeError("a technician's card always has a job")
    return uow.work.get(action.work_order_id)


def open_question(uow: UnitOfWork, work_order_id: UUID) -> InformationRequestRecord | None:
    """What our team asks the technician about their report."""
    found = uow.information_requests.page(
        status=InformationRequestStatus.OPEN,
        work_order_id=work_order_id,
        addressee=Role.TECHNICIAN,
        limit=1,
    )
    return found[0] if found else None


_PERMISSION: Mapping[ActionKind, Permission] = {
    ActionKind.REPORT_BLOCKER: ReportBlocker.required_permission,
    ActionKind.ADD_FILES: UploadJobFile.required_permission,
    ActionKind.SUBMIT_COMPLETION: SubmitCompletion.required_permission,
    ActionKind.ANSWER_QUESTION: Permission.INFORMATION_REQUEST_RESPOND,
}


def job_effect(
    uow: UnitOfWork,
    actor: ActorContext,
    action: NewAction,
    question: InformationRequestRecord | None,
) -> ActionEffect:
    """What a click does now. Raises when it is not possible, as the use case would, and when the
    job is not as it was when the card was made."""
    actor.require(_PERMISSION[action.kind])
    job = _job(uow, action)
    assignment, basis = uow.work.open_assignment(job.id), _basis(action.content)
    allowed = CAN_BE_BLOCKED if action.kind is ActionKind.REPORT_BLOCKER else WORK_UNDER_WAY
    if (
        assignment is None
        or assignment.technician_user_id != actor.user_id
        # The same technician can get the job again. That is a new beginning.
        or str(assignment.id) != basis.assignment_id
        or job.status not in allowed
    ):
        raise WorkOrderStateError(details={"current_status": job.status})
    if action.kind is ActionKind.REPORT_BLOCKER:
        if uow.work.open_blocker(job.id) is not None:
            raise AlreadyBlockedError()
        return ActionEffect.BLOCKER_REPORTED
    if action.kind is ActionKind.ADD_FILES:
        return ActionEffect.FILES_ADDED
    if action.kind is ActionKind.ANSWER_QUESTION:
        if question is None or question.status is not InformationRequestStatus.OPEN:
            raise InformationRequestNotOpenError()
        if not is_addressee(actor, question):
            raise PermissionDeniedError()
    elif open_question(uow, job.id) is not None:
        raise WorkOrderStateError(
            "Our team has asked something about the report. Answer that instead.",
            details={"current_status": job.status},
        )
    if basis_now(uow, job.id, assignment.id) != basis:
        raise WorkOrderStateError(_CHANGED, details={"current_status": job.status})
    return (
        ActionEffect.ANSWERED
        if action.kind is ActionKind.ANSWER_QUESTION
        else ActionEffect.REPORT_SENT
    )


def why_job_card_ended(
    uow: UnitOfWork, action: NewAction, question: InformationRequestRecord | None
) -> EndReason:
    """Why a card that waits cannot be confirmed any more."""
    job, basis = _job(uow, action), _basis(action.content)
    assignment = uow.work.open_assignment(job.id)
    if assignment is not None and str(assignment.id) != basis.assignment_id:
        return EndReason.NOT_POSSIBLE
    if action.kind is ActionKind.REPORT_BLOCKER:
        blocked = uow.work.open_blocker(job.id) is not None
        return EndReason.ALREADY_BLOCKED if blocked else EndReason.NOT_POSSIBLE
    if action.kind is ActionKind.ADD_FILES:
        return EndReason.NOT_POSSIBLE
    now = basis_now(uow, job.id, basis.assignment_id)
    if now.reports != basis.reports:
        return EndReason.REPORTED_ELSEWHERE
    if (
        action.kind is ActionKind.ANSWER_QUESTION
        and question is not None
        and question.status is not InformationRequestStatus.OPEN
    ):
        return EndReason.NOT_POSSIBLE
    return EndReason.JOB_CHANGED if now.entries != basis.entries else EndReason.NOT_POSSIBLE


# --- What a card shows ----------------------------------------------------------------------


def job_reference(uow: UnitOfWork, action: NewAction) -> JobOnCard:
    """Of the job as it is now. The click sends the version back."""
    job = _job(uow, action)
    return JobOnCard(id=job.id, reference=job.reference, status=job.status, version=job.version)


def report_on_card(content: Mapping[str, object]) -> CompletionContent:
    return content_of(cast("Mapping[str, object]", content["report"]))


def said_on_card(content: Mapping[str, object]) -> str | None:
    """The sentence in which the technician said whether it is fixed."""
    return cast("str | None", content.get("said"))


def report_lines(content: CompletionContent) -> Sequence[SavedLine]:
    """The whole report. What is empty is left out."""
    facts = as_facts(content)
    lines = []
    for key, label in REPORT_LABELS.items():
        value = facts[key]
        if value in (None, [], ""):
            continue
        shown = "\n".join(value) if isinstance(value, list) else str(value)
        lines.append(SavedLine(key=key, label=label, value=shown))
    return lines


def added_files(uow: UnitOfWork, actor: ActorContext, action: ActionRecord) -> list[EvidenceRecord]:
    """What this technician has added to the job since the card was made, until it was closed."""
    job = _job(uow, action)
    return [
        file
        for file in uow.evidence.for_complaint(job.complaint_id)
        if file.work_order_id == job.id
        and file.submitted_by_user_id == actor.user_id
        and file.used_for is FileUse.JOB
        and file.created_at >= action.created_at
        and (action.closed_at is None or file.created_at <= action.closed_at)
    ]


def job_lines(uow: UnitOfWork, actor: ActorContext, action: ActionRecord) -> Sequence[SavedLine]:
    """Not of an answer: its question says what the lines are called."""
    if action.kind is ActionKind.REPORT_BLOCKER:
        return [
            SavedLine(key="reason", label="What is in the way?", value=action.content["reason"]),
            SavedLine(
                key="description", label="In your words", value=action.content["description"]
            ),
        ]
    if action.kind is ActionKind.SUBMIT_COMPLETION:
        return report_lines(report_on_card(action.content))
    if action.status is not ActionStatus.DONE:
        return []
    names = [file.original_file_name for file in added_files(uow, actor, action)]
    return [SavedLine(key="files", label="Photos and files", value="\n".join(names))]


# --- The click ------------------------------------------------------------------------------


def change_job(
    uow: UnitOfWork, actor: ActorContext, action: ActionRecord, expected_version: int
) -> ActionEffect:
    """The complaint is locked. The use cases check the rights, the status and the version again,
    and lock the job."""
    if action.kind is ActionKind.ADD_FILES:
        actor.require(_PERMISSION[action.kind])
        # The upload has checked the job, and the files are saved. There is nothing left to refuse.
        return ActionEffect.FILES_ADDED
    question = (
        None
        if action.information_request_id is None
        else uow.information_requests.get(action.information_request_id)
    )
    effect, job = job_effect(uow, actor, action, question), _job(uow, action)
    if action.kind is ActionKind.SUBMIT_COMPLETION:
        SubmitCompletion(_IN_THE_CARD).submit_in(
            uow,
            actor,
            job.id,
            report_on_card(action.content),
            expected_version=expected_version,
        )
        return effect
    check_work_order_version(job, expected_version)
    if question is None:
        ReportBlocker(_IN_THE_CARD).report_in(
            uow,
            actor,
            job.id,
            reason=BlockerReason(str(action.content["reason"])),
            description=str(action.content["description"]),
        )
        return effect
    submit_answer(
        uow,
        actor,
        question.id,
        cast("Mapping[str, object]", action.content["answers"]),
        submitted_via=SubmittedVia.CHAT_TOOL,
    )
    return effect
