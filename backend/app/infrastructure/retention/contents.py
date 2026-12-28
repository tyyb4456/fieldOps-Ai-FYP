"""Takes the words and the files out of one complaint, and deletes chats (ADR 0016).

The complaint itself stays, with its number, its dates, its status and who did what. So all lists
and numbers stay right. The regular deletion and the one on request use the same functions.

Which columns hold words is in ``app.domain.retention.data``. A test writes something into each of
them, and looks for it afterwards.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Select, delete, func, literal, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.evidence.upload import preview_key
from app.application.files import FileStorage
from app.domain.evidence.enums import EvidenceStatus
from app.infrastructure.database.models import (
    AgentRun,
    AgentRunEvent,
    ApprovalDecision,
    ApprovalRequest,
    AuditEvent,
    AuditReason,
    Complaint,
    ComplaintNote,
    ComplaintStatusHistory,
    CompletionReport,
    CompletionSubmission,
    Conversation,
    EvidenceItem,
    InformationRequest,
    InformationResponse,
    InvestigationReport,
    Message,
    PreparedAction,
    TechnicianAssignment,
    TechnicianRecommendation,
    ToolExecution,
    WorkOrder,
    WorkOrderBlocker,
    WorkOrderUpdate,
)


@dataclass(frozen=True, slots=True)
class MarkedFile:
    """Its row says ``rejected``: nobody can open it any more, and the file goes next. When it
    breaks off here, ``discard_unused_files`` finds the row and goes on."""

    id: UUID
    storage_key: str


def empty_complaint(
    session: Session, organization_id: UUID, complaint_id: UUID, *, report_too: bool = False
) -> list[MarkedFile]:
    """In the transaction of the caller, who has locked the complaint and gives the files to
    ``delete_files`` after the commit.

    ``report_too``: also what the customer has read about the finished job. By age it stays, as the
    history of the equipment.
    """

    def of(table: Any) -> tuple[ColumnElement[bool], ...]:
        # Always with the organization: it is the first column of most indexes. Without it, one
        # complaint took 0.14 seconds.
        return table.organization_id == organization_id, table.complaint_id == complaint_id

    jobs = session.scalars(select(WorkOrder.id).where(*of(WorkOrder))).all()
    questions = session.scalars(select(InformationRequest.id).where(*of(InformationRequest))).all()
    reviews = session.scalars(select(ApprovalRequest.id).where(*of(ApprovalRequest))).all()

    def of_jobs(table: Any) -> tuple[ColumnElement[bool], ...]:
        return table.organization_id == organization_id, table.work_order_id.in_(jobs)

    def run(statement: object) -> None:
        session.execute(
            statement,  # type: ignore[call-overload]
            execution_options={"synchronize_session": False},
        )

    run(
        update(Complaint)
        .where(Complaint.id == complaint_id)
        .values(
            description="",
            summary=None,
            symptoms={},
            cancel_reason_text=None,
            content_deleted_at=func.now(),
            # Nobody has worked on it.
            updated_at=Complaint.updated_at,
        )
    )
    run(update(ComplaintStatusHistory).where(*of(ComplaintStatusHistory)).values(reason=None))
    run(delete(ComplaintNote).where(*of(ComplaintNote)))
    run(
        update(ApprovalRequest)
        .where(*of(ApprovalRequest))
        .values(reason=None, closed_reason=None, updated_at=ApprovalRequest.updated_at)
    )
    run(
        update(ApprovalDecision)
        .where(ApprovalDecision.approval_request_id.in_(reviews))
        .values(reason=None)
    )
    run(
        update(InformationRequest)
        .where(*of(InformationRequest))
        .values(prompt="", fields=[], updated_at=InformationRequest.updated_at)
    )
    run(
        update(InformationResponse)
        .where(InformationResponse.information_request_id.in_(questions))
        .values(answers={}, evidence_item_ids=[])
    )
    run(
        update(InvestigationReport)
        .where(*of(InvestigationReport))
        .values(summary="", findings={}, evidence=[])
    )
    run(
        update(TechnicianRecommendation)
        .where(*of(TechnicianRecommendation))
        .values(candidates=[], feedback=[])
    )
    run(
        update(WorkOrder)
        .where(*of(WorkOrder))
        .values(instructions=None, updated_at=WorkOrder.updated_at)
    )
    run(
        update(TechnicianAssignment)
        .where(*of_jobs(TechnicianAssignment))
        .values(rationale=None, criteria_snapshot=None, updated_at=TechnicianAssignment.updated_at)
    )
    run(delete(WorkOrderUpdate).where(*of_jobs(WorkOrderUpdate)))
    run(update(WorkOrderBlocker).where(*of_jobs(WorkOrderBlocker)).values(description=""))
    run(
        update(CompletionSubmission)
        .where(*of_jobs(CompletionSubmission))
        .values(
            work_performed=[],
            observations=[],
            parts_used=[],
            # A rule of the table wants one for a job that was not fixed.
            outcome_explanation=func.substr(CompletionSubmission.outcome_explanation, 1, 0),
            technician_notes=None,
            evidence_item_ids=[],
        )
    )
    run(update(CompletionReport).where(*of(CompletionReport)).values(evidence_item_ids=[]))
    if report_too:
        # The keys stay, because the report is still read.
        nothing: dict[str, object] = {
            "equipment": None,
            "work_performed": [],
            "parts_used": [],
            "observations": [],
        }
        run(
            update(CompletionReport)
            .where(*of(CompletionReport))
            .values(content=CompletionReport.content.op("||")(nothing))
        )
    _delete_cards(session, organization_id, complaint_id)
    _delete_reasons(session, organization_id, [complaint_id, *jobs, *questions])
    return mark_files(session, *of(EvidenceItem))


def _delete_cards(session: Session, organization_id: UUID, complaint_id: UUID) -> None:
    """What the assistant has prepared for it in a general chat is a copy of the words."""
    prepared = select(PreparedAction.id).where(
        PreparedAction.organization_id == organization_id,
        or_(
            PreparedAction.complaint_id == complaint_id,
            PreparedAction.follow_up_of_complaint_id == complaint_id,
        ),
    )
    ids = session.scalars(prepared).all()
    if ids:
        session.execute(delete(Message).where(Message.prepared_action_id.in_(ids)))
        session.execute(delete(PreparedAction).where(PreparedAction.id.in_(ids)))


def _delete_reasons(
    session: Session, organization_id: UUID, resource_ids: Collection[UUID]
) -> None:
    """What was typed beside the audit entries about these records. The entries stay."""
    entries = select(AuditEvent.id).where(
        AuditEvent.organization_id == organization_id,
        AuditEvent.resource_type.in_(("complaint", "work_order", "information_request")),
        AuditEvent.resource_id.in_(resource_ids),
    )
    session.execute(delete(AuditReason).where(AuditReason.id.in_(entries)))


# --- Files --------------------------------------------------------------------------------


def mark_files(session: Session, *of: object) -> list[MarkedFile]:
    rows = session.execute(
        update(EvidenceItem)
        .where(*of)  # type: ignore[arg-type]
        .values(status=EvidenceStatus.REJECTED)
        .returning(EvidenceItem.id, EvidenceItem.storage_key),
        execution_options={"synchronize_session": False},
    )
    return [MarkedFile(id, key) for id, key in rows]


def delete_files(
    session_factory: sessionmaker[Session], storage: FileStorage, files: Sequence[MarkedFile]
) -> None:
    """After the commit that has marked them: a storage can be slow. First the files, and then
    their rows, so a file never stays without somebody who knows it."""
    for file in files:
        storage.delete(file.storage_key)
        storage.delete(preview_key(file.storage_key))
    if files:
        with session_factory.begin() as session:
            session.execute(
                delete(EvidenceItem).where(
                    EvidenceItem.id.in_([file.id for file in files]),
                    EvidenceItem.status == EvidenceStatus.REJECTED,
                )
            )


# --- Chats --------------------------------------------------------------------------------


def about_complaints(complaint_ids: Collection[UUID]) -> Select[UUID]:
    """The chats of everybody about these complaints and their jobs."""
    jobs = select(WorkOrder.id).where(WorkOrder.complaint_id.in_(complaint_ids))
    return select(Conversation.id).where(
        or_(
            Conversation.linked_complaint_id.in_(complaint_ids),
            Conversation.linked_work_order_id.in_(jobs),
        )
    )


def delete_chats(session: Session, chat_ids: Collection[UUID]) -> int:
    """With everything that belongs to them. Answers point to messages and messages to answers, so
    all of them go in one statement: the database looks at the links at its end."""
    if not chat_ids:
        return 0
    # The first column of the indexes again.
    organizations = session.scalars(
        select(Conversation.organization_id).where(Conversation.id.in_(chat_ids)).distinct()
    ).all()
    runs = session.scalars(
        select(AgentRun.id).where(
            AgentRun.organization_id.in_(organizations), AgentRun.conversation_id.in_(chat_ids)
        )
    ).all()
    session.execute(
        update(Complaint)
        .where(Complaint.conversation_id.in_(chat_ids))
        .values(conversation_id=None, updated_at=Complaint.updated_at),
        execution_options={"synchronize_session": False},
    )
    session.execute(
        delete(ToolExecution).where(
            ToolExecution.organization_id.in_(organizations), ToolExecution.run_id.in_(runs)
        )
    )
    session.execute(delete(AgentRunEvent).where(AgentRunEvent.run_id.in_(runs)))
    together = [
        delete(table)
        .where(table.organization_id.in_(organizations), table.conversation_id.in_(chat_ids))
        .returning(literal(1))
        .cte(name)
        for name, table in (
            ("messages_gone", Message),
            ("actions_gone", PreparedAction),
            ("runs_gone", AgentRun),
        )
    ]
    session.execute(select(literal(1)).add_cte(*together))
    gone = session.execute(
        delete(Conversation).where(Conversation.id.in_(chat_ids)).returning(Conversation.id)
    )
    return len(gone.all())
