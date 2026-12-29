"""Complaints with their history, references, and links."""

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, fields
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Select, and_, exists, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from app.application.complaints.ports import (
    AssetFacts,
    AssetSummary,
    ComplaintFilter,
    ComplaintLink,
    ComplaintRecord,
    ComplaintView,
    ListedComplaint,
    NoteRecord,
    OwnAsset,
    StatusChange,
    TimelineEntry,
    WorkOrderLink,
)
from app.application.context import ActorContext
from app.common.exceptions import NotFoundError
from app.domain.assets.enums import AssetStatus
from app.domain.complaints.enums import ComplaintStatus, Severity
from app.domain.information_requests.enums import (
    InformationRequestKind,
    InformationRequestStatus,
)
from app.domain.organizations.enums import CustomerAccountStatus, Role
from app.domain.organizations.settings import OrganizationSettings
from app.domain.work_orders.rules import CLOSED_WORK
from app.infrastructure.database.base import TenantBase
from app.infrastructure.database.models import (
    Asset,
    AssetType,
    Complaint,
    ComplaintNote,
    ComplaintStatusHistory,
    CustomerAccount,
    CustomerAccountMember,
    InformationRequest,
    Organization,
    ReferenceCounter,
    User,
    WorkOrder,
)
from app.infrastructure.repositories.base import TenantRepository
from app.infrastructure.repositories.operations import ComplaintRepository, WorkOrderRepository


def complaint_record(row: Complaint) -> ComplaintRecord:
    return ComplaintRecord(**{f.name: getattr(row, f.name) for f in fields(ComplaintRecord)})


def _link(row: Complaint) -> ComplaintLink:
    return ComplaintLink(id=row.id, reference=row.reference, status=row.status)


def _asset_summary(asset: Asset, type_name: str) -> AssetSummary:
    return AssetSummary(
        id=asset.id,
        reference=asset.external_ref,
        type_name=type_name,
        manufacturer=asset.manufacturer,
        model=asset.model,
        serial_number=asset.serial_number,
        site_address=asset.site_address,
        location=asset.location,
    )


class SqlComplaintLifecycleRepository:
    """Implements ``app.application.complaints.ports.ComplaintLifecycleRepository``."""

    def __init__(self, session: Session, actor: ActorContext) -> None:
        self._session = session
        self._actor = actor
        self._organization_id = actor.organization_id
        # Both return only what this actor may see.
        self._complaints = ComplaintRepository(session, actor)
        self._work_orders = WorkOrderRepository(session, actor)

    def _rows[RowT: TenantBase](self, model: type[RowT]) -> TenantRepository[RowT]:
        return TenantRepository(model, self._session, self._organization_id)

    def settings(self) -> OrganizationSettings:
        organization = self._session.get_one(Organization, self._organization_id)
        return OrganizationSettings.read(organization.settings)

    def next_reference(self, prefix: str) -> str:
        # The row stays locked until the transaction ends, so numbers are never used twice.
        number = self._session.scalar(
            insert(ReferenceCounter)
            .values(id=uuid4(), organization_id=self._organization_id, prefix=prefix, last_number=1)
            .on_conflict_do_update(
                index_elements=["organization_id", "prefix"],
                set_={
                    "last_number": ReferenceCounter.last_number + 1,
                    "updated_at": func.now(),
                },
            )
            .returning(ReferenceCounter.last_number)
        )
        return f"{prefix}-{number}"

    def find_asset(self, asset_id: UUID, *, lock: bool = False) -> AssetFacts | None:
        row = self._rows(Asset).find(asset_id, for_update=lock)
        if row is None:
            return None
        return AssetFacts(
            id=row.id,
            customer_account_id=row.customer_account_id,
            asset_type_id=row.asset_type_id,
            service_region_id=row.service_region_id,
            active=row.status is AssetStatus.ACTIVE,
        )

    def asset_summary(self, asset_id: UUID) -> AssetSummary:
        asset = self._rows(Asset).get(asset_id)
        return _asset_summary(asset, self._rows(AssetType).get(asset.asset_type_id).name)

    def own_assets(
        self,
        *,
        text: str | None,
        asset_id: UUID | None = None,
        after_id: UUID | None,
        limit: int,
    ) -> Sequence[OwnAsset]:
        statement = (
            self._rows(Asset)
            .query()
            .with_only_columns(Asset, AssetType.name, CustomerAccount.name)
            .join(AssetType, AssetType.id == Asset.asset_type_id)
            .join(CustomerAccount, CustomerAccount.id == Asset.customer_account_id)
            .where(
                Asset.customer_account_id.in_(self._actor.account_ids),
                Asset.status == AssetStatus.ACTIVE,
                CustomerAccount.status == CustomerAccountStatus.ACTIVE,
            )
        )
        if asset_id is not None:
            statement = statement.where(Asset.id == asset_id)
        if text is not None:
            searched = (
                AssetType.name,
                Asset.manufacturer,
                Asset.model,
                Asset.external_ref,
                Asset.serial_number,
                Asset.site_address,
                Asset.location,
            )
            statement = statement.where(
                or_(*(column.icontains(text, autoescape=True) for column in searched))
            )
        if after_id is not None:
            # Also finds the place of an asset that was switched off since the last page.
            place, its_type = aliased(Asset), aliased(AssetType)
            position = (
                select(its_type.name, place.id)
                .join(its_type, its_type.id == place.asset_type_id)
                .where(
                    place.organization_id == self._organization_id,
                    place.customer_account_id.in_(self._actor.account_ids),
                    place.id == after_id,
                )
                .scalar_subquery()
            )
            statement = statement.where(tuple_(AssetType.name, Asset.id) > position)
        rows = self._session.execute(statement.order_by(AssetType.name, Asset.id).limit(limit))
        return [
            OwnAsset(
                **asdict(_asset_summary(asset, type_name)),
                customer_account_id=asset.customer_account_id,
                account_name=account_name,
            )
            for asset, type_name, account_name in rows
        ]

    def lock_account(self, account_id: UUID) -> bool:
        row = self._rows(CustomerAccount).get(account_id, for_update=True)
        return row.status is CustomerAccountStatus.ACTIVE

    def get(self, complaint_id: UUID, *, lock: bool = False) -> ComplaintRecord:
        return complaint_record(self._complaints.get(complaint_id, for_update=lock))

    def insert(self, values: Mapping[str, object]) -> ComplaintRecord:
        return complaint_record(self._rows(Complaint).add(Complaint(**values)))

    def update(self, complaint_id: UUID, values: Mapping[str, object]) -> ComplaintRecord:
        if "status" in values:
            raise ValueError("a status is changed with change_status")
        return self._save(complaint_id, values)

    def change_status(
        self, complaint_id: UUID, status: ComplaintStatus, values: Mapping[str, object]
    ) -> ComplaintRecord:
        changed = {"status_changed_at": func.now()}
        if self._complaints.get(complaint_id).status is status:
            changed = {}
        return self._save(complaint_id, {**values, "status": status, **changed})

    def _save(self, complaint_id: UUID, values: Mapping[str, object]) -> ComplaintRecord:
        row = self._complaints.get(complaint_id)
        for field, value in values.items():
            setattr(row, field, value)
        self._session.flush()
        return complaint_record(row)

    def add_history(
        self,
        complaint_id: UUID,
        *,
        previous: ComplaintStatus | None,
        new: ComplaintStatus,
        reason: str | None,
    ) -> UUID:
        entry = self._rows(ComplaintStatusHistory).add(
            ComplaintStatusHistory(
                complaint_id=complaint_id,
                previous_status=previous,
                new_status=new,
                actor_type=self._actor.actor_type,
                actor_id=self._actor.user_id,
                reason=reason,
                correlation_id=self._actor.request_id,
            )
        )
        return entry.id

    def changes(self, history_ids: Collection[UUID]) -> Mapping[UUID, StatusChange]:
        if not history_ids:
            return {}
        visible = self._complaints.query().with_only_columns(Complaint.id)
        later = aliased(ComplaintStatusHistory)
        has_later = exists().where(
            later.organization_id == ComplaintStatusHistory.organization_id,
            later.complaint_id == ComplaintStatusHistory.complaint_id,
            tuple_(later.created_at, later.id)
            > tuple_(ComplaintStatusHistory.created_at, ComplaintStatusHistory.id),
        )
        rows = self._session.execute(
            self._rows(ComplaintStatusHistory)
            .query()
            .with_only_columns(ComplaintStatusHistory, ~has_later)
            .where(
                ComplaintStatusHistory.id.in_(history_ids),
                ComplaintStatusHistory.complaint_id.in_(visible),
            )
        )
        return {
            row.id: StatusChange(
                id=row.id, status=row.new_status, reason=row.reason, is_newest=is_newest
            )
            for row, is_newest in rows
        }

    def add_note(
        self,
        complaint_id: UUID,
        body: str,
        *,
        author_role: Role,
        evidence_ids: Sequence[UUID] = (),
    ) -> NoteRecord:
        if self._actor.user_id is None:
            raise RuntimeError("only a person writes a note")
        row = self._rows(ComplaintNote).add(
            ComplaintNote(
                complaint_id=complaint_id,
                author_user_id=self._actor.user_id,
                author_role=author_role,
                body=body,
                evidence_item_ids=[str(evidence_id) for evidence_id in evidence_ids],
            )
        )
        return self.note(row.id)

    def note(self, note_id: UUID) -> NoteRecord:
        row = self._rows(ComplaintNote).get(note_id)
        ((_, note),) = self._notes(ComplaintNote.id == row.id)
        return note

    def _notes(self, *filters: Any) -> Sequence[tuple[UUID, NoteRecord]]:
        """Each with the ID of its complaint, oldest first."""
        rows = self._session.execute(
            self._rows(ComplaintNote)
            .query()
            .with_only_columns(ComplaintNote, User.display_name)
            .join(User, User.id == ComplaintNote.author_user_id)
            .where(*filters)
            .order_by(ComplaintNote.created_at, ComplaintNote.id)
        )
        return [
            (
                row.complaint_id,
                NoteRecord(id=row.id, body=row.body, author_name=name, created_at=row.created_at),
            )
            for row, name in rows
        ]

    def has_work_order(self, complaint_id: UUID) -> bool:
        return self._exists(WorkOrder.complaint_id == complaint_id)

    def _exists(self, *filters: Any) -> bool:
        return bool(
            self._session.scalar(
                select(exists(self._rows(WorkOrder).query().where(*filters).subquery()))
            )
        )

    def same_asset(self, account_id: UUID, asset_id: UUID) -> Sequence[ComplaintRecord]:
        rows = self._session.scalars(
            self._complaints.query()
            .where(Complaint.customer_account_id == account_id, Complaint.asset_id == asset_id)
            .order_by(Complaint.created_at.desc(), Complaint.id.desc())
        )
        return [complaint_record(row) for row in rows]

    def view(self, complaint_id: UUID) -> ComplaintView:
        found = self.views([complaint_id]).get(complaint_id)
        if found is None:
            raise NotFoundError()
        return found

    def views(self, complaint_ids: Collection[UUID]) -> Mapping[UUID, ComplaintView]:
        if not complaint_ids:
            return {}
        rows = self._session.execute(
            self._complaints.query()
            .with_only_columns(
                Complaint, CustomerAccount.name, User.display_name, Asset, AssetType.name
            )
            .join(CustomerAccount, CustomerAccount.id == Complaint.customer_account_id)
            .join(User, User.id == Complaint.created_by_user_id)
            .outerjoin(Asset, Asset.id == Complaint.asset_id)
            .outerjoin(AssetType, AssetType.id == Asset.asset_type_id)
            .where(Complaint.id.in_(complaint_ids))
        ).all()
        ids = [complaint.id for complaint, *_ in rows]
        related_ids = {one.related_complaint_id for one, *_ in rows} - {None}
        related: dict[UUID | None, ComplaintLink] = {
            row.id: _link(row)
            for row in self._session.scalars(
                self._complaints.query().where(Complaint.id.in_(related_ids))
            )
        }
        follow_ups: dict[UUID | None, list[ComplaintLink]] = defaultdict(list)
        for row in self._session.scalars(
            self._complaints.query()
            .where(Complaint.related_complaint_id.in_(ids))
            .order_by(Complaint.created_at, Complaint.id)
        ):
            follow_ups[row.related_complaint_id].append(_link(row))
        work_orders: dict[UUID, list[WorkOrderLink]] = defaultdict(list)
        for order in self._session.scalars(
            self._work_orders.query()
            .where(WorkOrder.complaint_id.in_(ids))
            .order_by(WorkOrder.created_at, WorkOrder.id)
        ):
            work_orders[order.complaint_id].append(
                WorkOrderLink(id=order.id, reference=order.reference, status=order.status)
            )
        # Also when the actor may not see the work order.
        started = set(
            self._session.scalars(
                self._rows(WorkOrder)
                .query()
                .with_only_columns(WorkOrder.complaint_id)
                .where(
                    WorkOrder.complaint_id.in_(ids),
                    WorkOrder.status.not_in(CLOSED_WORK),
                    WorkOrder.started_at.is_not(None),
                )
            )
        )
        due = {
            complaint_id: due_at
            for complaint_id, due_at in self._session.execute(
                select(InformationRequest.complaint_id, InformationRequest.due_at).where(
                    InformationRequest.organization_id == self._organization_id,
                    InformationRequest.complaint_id.in_(ids),
                    InformationRequest.kind == InformationRequestKind.RESOLUTION_CONFIRMATION,
                    InformationRequest.status == InformationRequestStatus.OPEN,
                )
            )
        }
        notes: dict[UUID, list[NoteRecord]] = defaultdict(list)
        for complaint_id, note in self._notes(ComplaintNote.complaint_id.in_(ids)):
            notes[complaint_id].append(note)
        return {
            complaint.id: ComplaintView(
                complaint=complaint_record(complaint),
                account_name=account_name,
                reported_by=reporter,
                asset=None if asset is None else _asset_summary(asset, type_name),
                work_started=complaint.id in started,
                confirmation_due_at=due.get(complaint.id),
                related_to=related.get(complaint.related_complaint_id),
                follow_ups=follow_ups[complaint.id],
                work_orders=work_orders[complaint.id],
                notes=notes[complaint.id],
            )
            for complaint, account_name, reporter, asset, type_name in rows
        }

    def page(
        self, wanted: ComplaintFilter, *, after_id: UUID | None, limit: int
    ) -> Sequence[ListedComplaint]:
        statement = (
            self._complaints.query()
            .with_only_columns(Complaint, CustomerAccount.name, AssetType.name, Asset.external_ref)
            .join(CustomerAccount, CustomerAccount.id == Complaint.customer_account_id)
            .outerjoin(Asset, Asset.id == Complaint.asset_id)
            .outerjoin(AssetType, AssetType.id == Asset.asset_type_id)
        )
        if wanted.statuses is not None:
            statement = statement.where(Complaint.status.in_(wanted.statuses))
        if wanted.priority is not None:
            statement = statement.where(Complaint.priority == wanted.priority)
        if wanted.account_ids is not None:
            statement = statement.where(Complaint.customer_account_id.in_(wanted.account_ids))
        if wanted.exclude_id is not None:
            statement = statement.where(Complaint.id != wanted.exclude_id)
        if wanted.reference is not None:
            statement = statement.where(Complaint.reference == wanted.reference)
        if wanted.text is not None:
            searched = (Complaint.reference, Complaint.description, CustomerAccount.name)
            statement = statement.where(
                or_(*(column.icontains(wanted.text, autoescape=True) for column in searched))
            )
        if after_id is not None:
            # Through the same visibility rule: a foreign ID in the cursor finds nothing.
            statement = statement.where(
                tuple_(Complaint.created_at, Complaint.id)
                < _position(self._complaints.query(), after_id)
            )
        rows = self._session.execute(
            statement.order_by(Complaint.created_at.desc(), Complaint.id.desc()).limit(limit)
        )
        return [
            ListedComplaint(
                **asdict(complaint_record(row)),
                account_name=account_name,
                asset_type=asset_type,
                asset_reference=asset_reference,
            )
            for row, account_name, asset_type, asset_reference in rows
        ]

    def count_by_status(
        self,
        *,
        statuses: Collection[ComplaintStatus] | None = None,
        severity: Severity | None = None,
    ) -> Mapping[ComplaintStatus, int]:
        statement = (
            self._complaints.query()
            .with_only_columns(Complaint.status, func.count())
            .group_by(Complaint.status)
        )
        if statuses is not None:
            statement = statement.where(Complaint.status.in_(statuses))
        if severity is not None:
            statement = statement.where(Complaint.severity == severity)
        return {status: number for status, number in self._session.execute(statement)}

    def timeline(
        self, complaint_id: UUID, *, after_id: UUID | None, limit: int
    ) -> Sequence[TimelineEntry]:
        visible = self._complaints.get(complaint_id)
        entries = self._rows(ComplaintStatusHistory).query()
        statement = (
            entries.with_only_columns(
                ComplaintStatusHistory, User.display_name, CustomerAccountMember.id
            )
            .outerjoin(User, User.id == ComplaintStatusHistory.actor_id)
            .outerjoin(
                CustomerAccountMember,
                and_(
                    CustomerAccountMember.user_id == ComplaintStatusHistory.actor_id,
                    CustomerAccountMember.customer_account_id == visible.customer_account_id,
                ),
            )
            .where(ComplaintStatusHistory.complaint_id == complaint_id)
            .order_by(ComplaintStatusHistory.created_at, ComplaintStatusHistory.id)
            .limit(limit)
        )
        if after_id is not None:
            position = select(ComplaintStatusHistory.created_at, ComplaintStatusHistory.id).where(
                ComplaintStatusHistory.organization_id == self._organization_id,
                ComplaintStatusHistory.complaint_id == complaint_id,
                ComplaintStatusHistory.id == after_id,
            )
            statement = statement.where(
                tuple_(ComplaintStatusHistory.created_at, ComplaintStatusHistory.id)
                > position.scalar_subquery()
            )
        return [
            TimelineEntry(
                id=entry.id,
                at=entry.created_at,
                previous_status=entry.previous_status,
                status=entry.new_status,
                reason=entry.reason,
                actor_type=entry.actor_type,
                actor_name=name,
                by_customer=member_id is not None,
            )
            for entry, name, member_id in self._session.execute(statement)
        ]


def _position(query: Select[Complaint], complaint_id: UUID) -> Any:
    return (
        query.where(Complaint.id == complaint_id)
        .with_only_columns(Complaint.created_at, Complaint.id)
        .correlate(None)
        .scalar_subquery()
    )
