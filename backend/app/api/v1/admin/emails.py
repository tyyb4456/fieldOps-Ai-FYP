"""Emails that failed (Doc 09 §28.2). Neither what they say, nor the address or the key."""

from datetime import datetime
from typing import Self
from uuid import UUID

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from app.api.dependencies.context import CurrentActor, IdempotencyKey, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, next_cursor
from app.api.v1.complaints.routes import Limit
from app.application.notifications.email_failures import ListFailedEmails, SendEmailAgain
from app.application.notifications.email_ports import FailedEmail
from app.application.paging import Page
from app.domain.notifications.emails import problem_of
from app.domain.notifications.enums import EmailProblem, NotificationType
from app.domain.organizations.enums import Role

router = APIRouter(prefix="/admin/emails", tags=["admin"])


class FailedEmailOut(BaseModel):
    email_id: UUID
    type: NotificationType = Field(description="What the email is about.")
    recipient_name: str
    recipient_role: Role
    complaint_id: UUID
    complaint_reference: str
    failed_at: datetime
    problem: EmailProblem

    @classmethod
    def of(cls, email: FailedEmail) -> Self:
        return cls(
            email_id=email.id,
            type=email.type,
            recipient_name=email.recipient_name,
            recipient_role=email.recipient_role,
            complaint_id=email.complaint_id,
            complaint_reference=email.complaint_reference,
            failed_at=email.failed_at,
            problem=problem_of(email.error_class, may_have_arrived=email.may_have_arrived),
        )


class FailedEmailPage(BaseModel):
    items: list[FailedEmailOut]
    next_cursor: str | None


class EmailAskedFor(BaseModel):
    email_id: UUID


@router.get("/failed")
def list_failed_emails(
    actor: CurrentActor, uow: UnitOfWorkFactoryDep, cursor: str | None = None, limit: Limit = 25
) -> FailedEmailPage:
    """The newest first. The people see everything in the app anyway."""
    rows = ListFailedEmails(uow).execute(
        actor, Page(after_id=decode_cursor(cursor), limit=limit + 1)
    )
    return FailedEmailPage(
        items=[FailedEmailOut.of(row) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit),
    )


@router.post("/{email_id}/send-again", status_code=status.HTTP_202_ACCEPTED)
def send_email_again(
    email_id: UUID,
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    idempotency_key: IdempotencyKey,
) -> EmailAskedFor:
    """It goes out afterwards, if it still makes sense and the person still wants emails."""
    SendEmailAgain(uow).execute(actor, email_id, idempotency_key=idempotency_key)
    return EmailAskedFor(email_id=email_id)
