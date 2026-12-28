"""Audit, idempotency, event receipts, and restores."""

import hashlib
import json
import re
from collections.abc import Mapping
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.application.context import ActorContext
from app.application.ports import StoredResult
from app.common.exceptions import IdempotencyKeyReusedError, OperationInProgressError
from app.common.types import AuditOutcome, IdempotencyStatus
from app.infrastructure.database.models import (
    AuditEvent,
    AuditReason,
    EventReceipt,
    IdempotencyRecord,
    Restore,
)
from app.infrastructure.observability.context import current_request_id


def _plain_json(value: Mapping[str, object]) -> dict[str, object]:
    """UUIDs and datetimes become strings, as they would in an API response."""
    plain: dict[str, object] = json.loads(json.dumps(dict(value), default=str))
    return plain


# Such as "virus", "STALLED" or "invalid_email_address".
_CODE = re.compile(r"[A-Za-z0-9_.]{1,80}")


class SqlAuditLog:
    """Append-only: there is deliberately no method to change or delete an event."""

    def __init__(self, session: Session, actor: ActorContext) -> None:
        self._session = session
        self._actor = actor

    def record(
        self,
        *,
        action: str,
        resource_type: str,
        resource_id: UUID | None,
        outcome: AuditOutcome = AuditOutcome.SUCCEEDED,
        reason: str | None = None,
        code: str | None = None,
        changes: Mapping[str, object] | None = None,
    ) -> None:
        if code is not None and _CODE.fullmatch(code) is None:
            raise ValueError("a code of ours has no words: give what a person typed as the reason")
        entry_id = uuid4()
        self._session.add(
            AuditEvent(
                id=entry_id,
                organization_id=self._actor.organization_id,
                actor_type=self._actor.actor_type,
                actor_id=self._actor.user_id,
                source=self._actor.source,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                outcome=outcome,
                reason=code,
                changes=None if changes is None else _plain_json(changes),
                request_id=self._actor.request_id or current_request_id(),
            )
        )
        if reason is not None:
            self._session.add(
                AuditReason(id=entry_id, organization_id=self._actor.organization_id, text=reason)
            )


class SqlEventReceipts:
    """Implements ``app.application.ports.EventReceipts``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._organization_id = organization_id

    def has(self, event_id: UUID, consumer: str) -> bool:
        found = self._session.scalar(
            select(EventReceipt.id).where(
                EventReceipt.organization_id == self._organization_id,
                EventReceipt.event_id == event_id,
                EventReceipt.consumer == consumer,
            )
        )
        return found is not None

    def add(self, event_id: UUID, consumer: str) -> bool:
        # Waits for another transaction that is adding the same one.
        added = self._session.scalar(
            insert(EventReceipt)
            .values(
                id=uuid4(),
                organization_id=self._organization_id,
                event_id=event_id,
                consumer=consumer,
            )
            .on_conflict_do_nothing(constraint="uq_event_receipts_event_id_consumer")
            .returning(EventReceipt.id)
        )
        return added is not None


class SqlRestores:
    """Implements ``app.application.ports.Restores``. The table has a row for each restore, so it
    is nearly always empty."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def is_open(self) -> bool:
        found = self._session.scalar(select(Restore.id).where(Restore.released_at.is_(None)))
        return found is not None


def request_fingerprint(request: Mapping[str, object]) -> str:
    canonical = json.dumps(dict(request), sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class SqlIdempotencyStore:
    """The key is claimed in the same transaction as the business change.

    A second request with the same key waits on the unique constraint until the
    first one ends. If that commits, the second returns its result. If it rolls
    back, the key disappears with it and the second request runs normally.
    """

    def __init__(self, session: Session, actor: ActorContext) -> None:
        self._session = session
        self._actor = actor

    def begin(
        self, *, operation: str, key: str, request: Mapping[str, object]
    ) -> StoredResult | None:
        fingerprint = request_fingerprint(request)
        claimed = self._session.scalar(
            insert(IdempotencyRecord)
            .values(
                id=uuid4(),
                organization_id=self._actor.organization_id,
                actor_type=self._actor.actor_type,
                actor_id=self._actor.user_id,
                operation=operation,
                key=key,
                request_fingerprint=fingerprint,
                status=IdempotencyStatus.IN_PROGRESS,
            )
            .on_conflict_do_nothing(constraint="uq_idempotency_records_scope")
            .returning(IdempotencyRecord.id)
        )
        if claimed is not None:
            return None

        record = self._load(operation, key)
        if record.request_fingerprint != fingerprint:
            raise IdempotencyKeyReusedError()
        if record.status is IdempotencyStatus.IN_PROGRESS:
            raise OperationInProgressError()
        return StoredResult(resource_id=record.resource_id, result=record.result or {})

    def complete(
        self,
        *,
        operation: str,
        key: str,
        resource_id: UUID | None,
        result: Mapping[str, object],
    ) -> None:
        record = self._load(operation, key)
        record.status = IdempotencyStatus.COMPLETED
        record.resource_id = resource_id
        record.result = _plain_json(result)
        record.completed_at = func.now()
        self._session.flush()

    def _load(self, operation: str, key: str) -> IdempotencyRecord:
        return self._session.scalars(
            select(IdempotencyRecord).where(
                IdempotencyRecord.organization_id == self._actor.organization_id,
                IdempotencyRecord.actor_type == self._actor.actor_type,
                IdempotencyRecord.actor_id.is_not_distinct_from(self._actor.user_id),
                IdempotencyRecord.operation == operation,
                IdempotencyRecord.key == key,
            )
        ).one()
