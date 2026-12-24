"""What the assistant has prepared (Doc 03 §4.4)."""

from collections.abc import Collection, Mapping, Sequence
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.application.conversations.action_ports import ActionRecord, NewAction
from app.common.exceptions import NotFoundError
from app.domain.conversations.actions import ActionEffect, ActionStatus
from app.infrastructure.database.models import PreparedAction
from app.infrastructure.repositories.base import TenantRepository


def _record(row: PreparedAction) -> ActionRecord:
    return ActionRecord(
        id=row.id,
        conversation_id=row.conversation_id,
        run_id=row.run_id,
        kind=row.kind,
        complaint_id=row.complaint_id,
        information_request_id=row.information_request_id,
        asset_id=row.asset_id,
        follow_up_of_complaint_id=row.follow_up_of_complaint_id,
        approval_request_id=row.approval_request_id,
        technician_id=row.technician_profile_id,
        assignment_id=row.assignment_id,
        work_order_id=row.work_order_id,
        content=row.content,
        status=row.status,
        result=row.result,
        error_code=row.error_code,
        error_details=row.error_details,
        expires_at=row.expires_at,
        closed_at=row.closed_at,
        created_at=row.created_at,
    )


class SqlPreparedActionRepository:
    """Implements ``app.application.conversations.action_ports.PreparedActionRepository``."""

    def __init__(self, session: Session, organization_id: UUID) -> None:
        self._session = session
        self._rows = TenantRepository(PreparedAction, session, organization_id)

    def add(self, new: NewAction) -> ActionRecord:
        return _record(
            self._rows.add(
                PreparedAction(
                    conversation_id=new.conversation_id,
                    run_id=new.run_id,
                    kind=new.kind,
                    complaint_id=new.complaint_id,
                    information_request_id=new.information_request_id,
                    asset_id=new.asset_id,
                    follow_up_of_complaint_id=new.follow_up_of_complaint_id,
                    approval_request_id=new.approval_request_id,
                    technician_profile_id=new.technician_id,
                    assignment_id=new.assignment_id,
                    work_order_id=new.work_order_id,
                    content=dict(new.content),
                    status=ActionStatus.OPEN,
                    expires_at=new.expires_at,
                )
            )
        )

    def get(self, conversation_id: UUID, action_id: UUID) -> ActionRecord:
        row = self._session.scalars(
            self._rows.query()
            .where(
                PreparedAction.conversation_id == conversation_id, PreparedAction.id == action_id
            )
            .execution_options(populate_existing=True)
        ).one_or_none()
        if row is None:
            raise NotFoundError()
        return _record(row)

    def find(self, action_ids: Collection[UUID]) -> Mapping[UUID, ActionRecord]:
        if not action_ids:
            return {}
        rows = self._session.scalars(
            self._rows.query()
            .where(PreparedAction.id.in_(action_ids))
            .execution_options(populate_existing=True)
        )
        return {row.id: _record(row) for row in rows}

    def open_in(self, conversation_id: UUID) -> ActionRecord | None:
        row = self._session.scalars(
            self._rows.query()
            .where(
                PreparedAction.conversation_id == conversation_id,
                PreparedAction.status == ActionStatus.OPEN,
            )
            .execution_options(populate_existing=True)
        ).one_or_none()
        return None if row is None else _record(row)

    def latest(self, conversation_id: UUID, *, limit: int) -> Sequence[ActionRecord]:
        rows = self._session.scalars(
            self._rows.query()
            .where(PreparedAction.conversation_id == conversation_id)
            .order_by(PreparedAction.created_at.desc(), PreparedAction.id.desc())
            .limit(limit)
        )
        return [_record(row) for row in rows]

    def close(
        self,
        action_id: UUID,
        status: ActionStatus,
        *,
        result: ActionEffect | None = None,
        error_code: str | None = None,
        error_details: Mapping[str, object] | None = None,
        created_complaint_id: UUID | None = None,
    ) -> None:
        row = self._rows.get(action_id)
        row.status = status
        row.result = result
        row.error_code = error_code
        if error_details is not None:
            row.error_details = dict(error_details)
        if created_complaint_id is not None:
            row.complaint_id = created_complaint_id
        row.closed_at = func.clock_timestamp()
        self._session.flush()
