"""What a person was notified of (Doc 09 §12.5). Everybody sees only their own."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.api.dependencies.context import CurrentActor, UnitOfWorkFactoryDep
from app.api.pagination import decode_cursor, next_cursor
from app.api.v1.notifications.schemas import (
    NotificationOut,
    NotificationPage,
    ReadUpTo,
    UnreadNotifications,
)
from app.application.notifications.read import (
    CountUnreadNotifications,
    ListNotifications,
    MarkAllNotificationsRead,
    MarkNotificationRead,
)

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("")
def list_notifications(
    actor: CurrentActor,
    uow: UnitOfWorkFactoryDep,
    unread: bool = False,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> NotificationPage:
    """The newest first, of all roles of the person. `unread` leaves out what was read."""
    rows = ListNotifications(uow).execute(
        actor, only_unread=unread, after_id=decode_cursor(cursor), limit=limit + 1
    )
    return NotificationPage(
        items=[NotificationOut.of(row) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit),
    )


@router.get("/unread")
def count_unread_notifications(
    actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> UnreadNotifications:
    """The number on the bell."""
    return UnreadNotifications(unread=CountUnreadNotifications(uow).execute(actor))


@router.put("/read")
def mark_all_notifications_read(
    body: ReadUpTo, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> UnreadNotifications:
    """All up to this one. What came later stays unread, because the person has not seen it."""
    return UnreadNotifications(unread=MarkAllNotificationsRead(uow).execute(actor, body.up_to))


@router.put("/{notification_id}/read")
def mark_notification_read(
    notification_id: UUID, actor: CurrentActor, uow: UnitOfWorkFactoryDep
) -> UnreadNotifications:
    """Repeating it changes nothing."""
    return UnreadNotifications(unread=MarkNotificationRead(uow).execute(actor, notification_id))
