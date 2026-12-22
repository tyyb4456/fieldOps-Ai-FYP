"""What the assistant has prepared, in the database (Doc 03 §4.4)."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.domain.conversations.actions import ActionEffect, ActionKind, ActionStatus


@dataclass(frozen=True, slots=True, kw_only=True)
class NewAction:
    conversation_id: UUID
    run_id: UUID
    kind: ActionKind
    # None for a new problem, until the customer has confirmed it.
    complaint_id: UUID | None
    # Only for an answer.
    information_request_id: UUID | None = None
    # Only for a new problem, and both can be missing.
    asset_id: UUID | None = None
    follow_up_of_complaint_id: UUID | None = None
    # Only for an admin's decision: the review.
    approval_request_id: UUID | None = None
    # Exactly what will be saved: the ``reason``, the ``answers``, the new problem, or the
    # ``decision`` with its ``comment``.
    content: Mapping[str, object]
    expires_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class ActionRecord(NewAction):
    id: UUID
    status: ActionStatus
    result: ActionEffect | None
    error_code: str | None
    closed_at: datetime | None
    created_at: datetime


class PreparedActionRepository(Protocol):
    """It does not check whose conversation it is: call ``uow.conversations.get`` first. Who adds
    or closes one locks the conversation first."""

    def add(self, new: NewAction) -> ActionRecord: ...

    def get(self, conversation_id: UUID, action_id: UUID) -> ActionRecord:
        """As it is now. Raises ``NotFoundError``, also for one of another conversation."""
        ...

    def find(self, action_ids: Collection[UUID]) -> Mapping[UUID, ActionRecord]: ...

    def open_in(self, conversation_id: UUID) -> ActionRecord | None:
        """It can have expired."""
        ...

    def latest(self, conversation_id: UUID, *, limit: int) -> Sequence[ActionRecord]:
        """The newest first."""
        ...

    def close(
        self,
        action_id: UUID,
        status: ActionStatus,
        *,
        result: ActionEffect | None = None,
        error_code: str | None = None,
        created_complaint_id: UUID | None = None,
    ) -> None: ...
