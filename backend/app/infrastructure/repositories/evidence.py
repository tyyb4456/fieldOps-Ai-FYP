"""Photos and files, limited to what the actor may see (ADR 0008, decision 17).

Admins see every used file. A customer sees the files of their own account's side, and
those of the technician that an admin shared with the report of a finished job (ADR 0015). A
technician sees the customer's files of a complaint they work on, and the files of their own
jobs. Nobody sees a draft or an unfinished upload: only its uploader uses it, by its ID. A file
that is being checked or was refused is in the lists, and ``read.py`` does not open it.
"""

from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Interval,
    Select,
    String,
    and_,
    cast,
    delete,
    exists,
    false,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.orm import Session, sessionmaker

from app.application.context import ActorContext
from app.application.evidence.checking import EVIDENCE, FIRST_WAIT, LONGEST_WAIT
from app.application.evidence.ports import EvidenceRecord, EvidenceRef, NewEvidence
from app.application.permissions import ALL_COMPLAINTS, Permission
from app.common.exceptions import NotFoundError
from app.common.types import OutboxStatus
from app.domain.evidence.enums import SHOWN, EvidenceStatus, FileRefusal, FileUse
from app.domain.organizations.enums import Role
from app.domain.work_orders.enums import WorkOrderStatus
from app.infrastructure.database.errors import translate_database_error
from app.infrastructure.database.models import (
    Complaint,
    CompletionReport,
    EvidenceItem,
    OutboxEvent,
    WorkOrder,
)
from app.infrastructure.repositories.base import TenantRepository, lock_person
from app.infrastructure.repositories.operations import assigned_to


def _record(row: EvidenceItem) -> EvidenceRecord:
    return EvidenceRecord(
        id=row.id,
        complaint_id=row.complaint_id,
        work_order_id=row.work_order_id,
        submitted_by_user_id=row.submitted_by_user_id,
        submitted_role=row.submitted_role,
        evidence_type=row.evidence_type,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
        checksum_sha256=row.checksum_sha256,
        original_file_name=row.original_file_name,
        description=row.description,
        storage_key=row.storage_key,
        status=row.status,
        refusal=row.refusal,
        used_for=row.used_for,
        used_by_id=row.used_by_id,
        created_at=row.created_at,
    )


class SqlEvidenceRepository:
    """Implements ``app.application.evidence.ports.EvidenceRepository``."""

    def __init__(self, session: Session, actor: ActorContext) -> None:
        self._session = session
        self._actor = actor
        self._rows = TenantRepository(EvidenceItem, session, actor.organization_id)

    def _visible(self) -> Select[EvidenceItem]:
        actor = self._actor
        shown = self._rows.query().where(
            EvidenceItem.status.in_(SHOWN), EvidenceItem.used_for.is_not(None)
        )
        if ALL_COMPLAINTS & actor.permissions:
            return shown
        allowed: list[ColumnElement[bool]] = [false()]
        from_customer = EvidenceItem.submitted_role == Role.CUSTOMER
        if Permission.COMPLAINT_READ_OWN in actor.permissions:
            own_complaints = select(Complaint.id).where(
                Complaint.organization_id == actor.organization_id,
                Complaint.customer_account_id.in_(actor.account_ids),
            )
            allowed += [
                and_(from_customer, EvidenceItem.complaint_id.in_(own_complaints)),
                and_(self._shared(), EvidenceItem.complaint_id.in_(own_complaints)),
            ]
        if Permission.COMPLAINT_READ_ASSIGNED in actor.permissions:
            own_jobs = select(WorkOrder.id).where(
                WorkOrder.organization_id == actor.organization_id, assigned_to(actor)
            )
            own_complaints = select(WorkOrder.complaint_id).where(
                WorkOrder.organization_id == actor.organization_id, assigned_to(actor)
            )
            allowed += [
                and_(from_customer, EvidenceItem.complaint_id.in_(own_complaints)),
                and_(
                    EvidenceItem.submitted_role == Role.TECHNICIAN,
                    EvidenceItem.work_order_id.in_(own_jobs),
                ),
            ]
        return shown.where(or_(*allowed))

    def _shared(self) -> ColumnElement[bool]:
        """Chosen by an admin for the customer. Not before the job is finished."""
        return exists().where(
            CompletionReport.organization_id == self._actor.organization_id,
            CompletionReport.work_order_id == EvidenceItem.work_order_id,
            CompletionReport.evidence_item_ids.has_key(cast(EvidenceItem.id, String)),
            WorkOrder.id == CompletionReport.work_order_id,
            WorkOrder.status == WorkOrderStatus.COMPLETED,
        )

    def add(self, new: NewEvidence) -> EvidenceRecord:
        if self._actor.user_id is None:
            raise RuntimeError("only a person uploads a file")
        row = self._rows.add(
            EvidenceItem(
                id=new.id,
                complaint_id=new.complaint_id,
                work_order_id=new.work_order_id,
                submitted_by_user_id=self._actor.user_id,
                submitted_role=new.submitted_role,
                evidence_type=new.evidence_type,
                content_type=new.content_type,
                size_bytes=new.size_bytes,
                checksum_sha256=new.checksum_sha256,
                original_file_name=new.original_file_name,
                description=new.description,
                storage_key=new.storage_key,
                status=EvidenceStatus.PENDING,
                used_for=new.used_for,
                used_by_id=new.used_by_id,
            )
        )
        return _record(row)

    def get(self, evidence_id: UUID, *, lock: bool = False) -> EvidenceRecord:
        return _record(self._rows.get(evidence_id, for_update=lock))

    def lock_many(self, evidence_ids: Collection[UUID]) -> Sequence[EvidenceRecord]:
        rows = self._session.scalars(
            self._rows.query()
            .where(EvidenceItem.id.in_(evidence_ids))
            .order_by(EvidenceItem.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return [_record(row) for row in rows]

    def visible(self, evidence_id: UUID) -> EvidenceRecord:
        row = self._session.scalars(self._visible().where(EvidenceItem.id == evidence_id)).first()
        if row is None:
            raise NotFoundError()
        return _record(row)

    def for_complaint(self, complaint_id: UUID) -> Sequence[EvidenceRecord]:
        rows = self._session.scalars(
            self._visible()
            .where(EvidenceItem.complaint_id == complaint_id)
            .order_by(EvidenceItem.created_at, EvidenceItem.id)
        )
        return [_record(row) for row in rows]

    def _count(self, *conditions: Any) -> int:
        statement = (
            self._rows.query().with_only_columns(func.count(EvidenceItem.id)).where(*conditions)
        )
        return int(self._session.scalar(statement) or 0)

    def count_for_complaint(self, complaint_id: UUID) -> int:
        return self._count(
            EvidenceItem.complaint_id == complaint_id,
            EvidenceItem.status != EvidenceStatus.REJECTED,
        )

    def times_since(self, user_id: UUID, since: datetime) -> Sequence[datetime]:
        lock_person(self._session, user_id)
        return self._session.scalars(
            select(EvidenceItem.created_at).where(
                EvidenceItem.organization_id == self._actor.organization_id,
                EvidenceItem.submitted_by_user_id == user_id,
                EvidenceItem.created_at > since,
            )
        ).all()

    def _change(self, evidence_ids: Collection[UUID], **values: Any) -> None:
        self._session.execute(
            update(EvidenceItem)
            .where(
                EvidenceItem.organization_id == self._actor.organization_id,
                EvidenceItem.id.in_(evidence_ids),
            )
            .values(**values, updated_at=func.now())
            .execution_options(synchronize_session=False)
        )

    def finish(self, evidence_id: UUID, status: EvidenceStatus) -> EvidenceRecord:
        self._change([evidence_id], status=status)
        return self.get(evidence_id)

    def count_check(self, evidence_id: UUID, *, at: datetime) -> None:
        self._change(
            [evidence_id], check_attempts=EvidenceItem.check_attempts + 1, last_check_at=at
        )

    def accept(self, evidence_id: UUID) -> None:
        self._change([evidence_id], status=EvidenceStatus.AVAILABLE)

    def refuse(self, evidence_id: UUID, refusal: FileRefusal) -> None:
        self._change([evidence_id], status=EvidenceStatus.REFUSED, refusal=refusal)

    def use(self, evidence_ids: Collection[UUID], used_for: FileUse, used_by_id: UUID) -> None:
        self._change(evidence_ids, used_for=used_for, used_by_id=used_by_id)

    def discard(self, evidence_id: UUID) -> None:
        self._change([evidence_id], status=EvidenceStatus.REJECTED)

    def delete(self, evidence_id: UUID) -> None:
        self._session.execute(
            delete(EvidenceItem).where(
                EvidenceItem.organization_id == self._actor.organization_id,
                EvidenceItem.id == evidence_id,
            )
        )


class SqlEvidenceDirectory:
    """Implements ``app.application.evidence.ports.EvidenceDirectory``.

    It looks at the files of all organizations, but gives out nothing except their IDs.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @contextmanager
    def _read(self) -> Iterator[Session]:
        try:
            with self._session_factory() as session:
                yield session
        except Exception as error:
            if (translated := translate_database_error(error)) is not None:
                raise translated from error
            raise

    def unused(
        self, *, drafts_before: datetime, unfinished_before: datetime, limit: int
    ) -> Sequence[EvidenceRef]:
        status = EvidenceItem.status
        with self._read() as session:
            rows = session.execute(
                select(EvidenceItem.id, EvidenceItem.organization_id)
                .where(
                    # The same condition as the partial index, so it is used.
                    or_(EvidenceItem.used_for.is_(None), status != EvidenceStatus.AVAILABLE),
                    or_(
                        status == EvidenceStatus.REJECTED,
                        and_(
                            status == EvidenceStatus.PENDING,
                            EvidenceItem.created_at < unfinished_before,
                        ),
                        and_(
                            EvidenceItem.used_for.is_(None),
                            status != EvidenceStatus.PENDING,
                            EvidenceItem.created_at < drafts_before,
                        ),
                    ),
                )
                .order_by(EvidenceItem.created_at, EvidenceItem.id)
                .limit(limit)
            )
            return [EvidenceRef(id=row.id, organization_id=row.organization_id) for row in rows]

    def forgotten_checks(self, *, now: datetime, limit: int) -> Sequence[EvidenceRef]:
        has_event = exists().where(
            OutboxEvent.organization_id == EvidenceItem.organization_id,
            OutboxEvent.aggregate_type == EVIDENCE,
            OutboxEvent.aggregate_id == EvidenceItem.id,
            # Its task can still be waiting for a free worker.
            or_(
                OutboxEvent.status == OutboxStatus.PENDING,
                OutboxEvent.dispatched_at > now - FIRST_WAIT,
            ),
        )
        # Twice as long after each scan. Limited first, because the power would grow too large.
        seconds = func.least(
            FIRST_WAIT.total_seconds() * func.power(2, func.least(EvidenceItem.check_attempts, 10)),
            LONGEST_WAIT.total_seconds(),
        )
        wait = func.make_interval(0, 0, 0, 0, 0, 0, seconds, type_=Interval)
        with self._read() as session:
            rows = session.execute(
                select(EvidenceItem.id, EvidenceItem.organization_id)
                .where(
                    EvidenceItem.status == EvidenceStatus.CHECKING,
                    or_(
                        EvidenceItem.last_check_at.is_(None),
                        EvidenceItem.last_check_at + wait < now,
                    ),
                    ~has_event,
                )
                .order_by(EvidenceItem.created_at, EvidenceItem.id)
                .limit(limit)
            )
            return [EvidenceRef(id=row.id, organization_id=row.organization_id) for row in rows]
