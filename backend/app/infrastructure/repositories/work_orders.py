"""Work orders with their assignments, required skills, updates, and reports."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import fields
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.orm import Session, aliased

from app.application.context import ActorContext
from app.application.work_orders.ports import (
    AssignmentRecord,
    BlockerRecord,
    NewWorkUpdate,
    SubmissionRecord,
    WorkOrderRecord,
    WorkUpdateRecord,
)
from app.common.exceptions import NotFoundError
from app.domain.assets.enums import SkillRequirement
from app.domain.technicians.eligibility import JobSkill
from app.domain.work_orders.completion import CompletionContent
from app.domain.work_orders.enums import (
    AssignmentStatus,
    BlockerEnd,
    BlockerReason,
    ValidationResult,
    WorkOrderStatus,
)
from app.domain.work_orders.rules import CLOSED_WORK
from app.infrastructure.database.base import TenantBase
from app.infrastructure.database.models import (
    CompletionSubmission,
    Skill,
    TechnicianAssignment,
    TechnicianProfile,
    User,
    WorkOrder,
    WorkOrderBlocker,
    WorkOrderRequiredSkill,
    WorkOrderUpdate,
)
from app.infrastructure.repositories.base import TenantRepository
from app.infrastructure.repositories.operations import WorkOrderRepository, assigned_to
from app.infrastructure.repositories.technicians import OPEN_ASSIGNMENTS


def _record(row: WorkOrder) -> WorkOrderRecord:
    return WorkOrderRecord(**{f.name: getattr(row, f.name) for f in fields(WorkOrderRecord)})


class SqlWorkRepository:
    """Implements ``app.application.work_orders.ports.WorkRepository``."""

    def __init__(self, session: Session, actor: ActorContext) -> None:
        self._session = session
        self._actor = actor
        # Only what this actor may see.
        self._work_orders = WorkOrderRepository(session, actor)

    def _rows[RowT: TenantBase](self, model: type[RowT]) -> TenantRepository[RowT]:
        return TenantRepository(model, self._session, self._actor.organization_id)

    def _author(self) -> UUID:
        if self._actor.user_id is None:
            raise RuntimeError("only a person reports work")
        return self._actor.user_id

    # --- Work orders ----------------------------------------------------------------------

    def get(self, work_order_id: UUID, *, lock: bool = False) -> WorkOrderRecord:
        return _record(self._work_orders.get(work_order_id, for_update=lock))

    def open_for(self, complaint_id: UUID) -> WorkOrderRecord | None:
        row = self._session.scalars(
            self._rows(WorkOrder)
            .query()
            .where(WorkOrder.complaint_id == complaint_id, WorkOrder.status.not_in(CLOSED_WORK))
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()
        return None if row is None else _record(row)

    def completed_for(self, complaint_id: UUID) -> Sequence[WorkOrderRecord]:
        rows = self._session.scalars(
            self._rows(WorkOrder)
            .query()
            .where(
                WorkOrder.complaint_id == complaint_id,
                WorkOrder.status == WorkOrderStatus.COMPLETED,
            )
            .order_by(WorkOrder.created_at, WorkOrder.id)
        )
        return [_record(row) for row in rows]

    def assigned_page(
        self,
        *,
        statuses: Collection[WorkOrderStatus] | None,
        reference: str | None = None,
        after_id: UUID | None,
        limit: int,
    ) -> Sequence[WorkOrderRecord]:
        # Not the general rule: an admin who is also a technician sees everything there.
        own = self._rows(WorkOrder).query().where(assigned_to(self._actor))
        statement = own
        if statuses is not None:
            statement = statement.where(WorkOrder.status.in_(statuses))
        if reference is not None:
            statement = statement.where(WorkOrder.reference == reference)
        if after_id is not None:
            # Through the same rule: a foreign ID in the cursor finds nothing.
            position = (
                own.where(WorkOrder.id == after_id)
                .with_only_columns(WorkOrder.created_at, WorkOrder.id)
                .correlate(None)
                .scalar_subquery()
            )
            statement = statement.where(tuple_(WorkOrder.created_at, WorkOrder.id) < position)
        rows = self._session.scalars(
            statement.order_by(WorkOrder.created_at.desc(), WorkOrder.id.desc()).limit(limit)
        )
        return [_record(row) for row in rows]

    def insert(self, values: Mapping[str, object]) -> WorkOrderRecord:
        return _record(self._rows(WorkOrder).add(WorkOrder(**values)))

    def change_status(
        self, work_order_id: UUID, status: WorkOrderStatus, values: Mapping[str, object]
    ) -> WorkOrderRecord:
        row = self._rows(WorkOrder).get(work_order_id)
        for field, value in {**values, "status": status}.items():
            setattr(row, field, value)
        self._session.flush()
        return _record(row)

    # --- Required skills ------------------------------------------------------------------

    def required_skills(self, work_order_id: UUID) -> tuple[JobSkill, ...]:
        rows = self._session.execute(
            self._rows(WorkOrderRequiredSkill)
            .query()
            .with_only_columns(WorkOrderRequiredSkill, Skill.code)
            .join(Skill, Skill.id == WorkOrderRequiredSkill.skill_id)
            .where(WorkOrderRequiredSkill.work_order_id == work_order_id)
            .order_by(Skill.code)
        )
        return tuple(JobSkill(row.skill_id, code, row.requirement) for row, code in rows)

    def replace_required_skills(
        self, work_order_id: UUID, skills: Mapping[UUID, SkillRequirement]
    ) -> WorkOrderRecord:
        self._session.execute(
            delete(WorkOrderRequiredSkill).where(
                WorkOrderRequiredSkill.organization_id == self._actor.organization_id,
                WorkOrderRequiredSkill.work_order_id == work_order_id,
            )
        )
        self._session.add_all(
            WorkOrderRequiredSkill(
                organization_id=self._actor.organization_id,
                work_order_id=work_order_id,
                skill_id=skill_id,
                requirement=requirement,
            )
            for skill_id, requirement in skills.items()
        )
        row = self._rows(WorkOrder).get(work_order_id)
        # No column of the work order changed, but its version must go up.
        row.updated_at = func.now()
        self._session.flush()
        return _record(row)

    # --- Assignments ----------------------------------------------------------------------

    def _assignments(self, *filters: Any) -> Sequence[AssignmentRecord]:
        rows = self._session.execute(
            self._rows(TechnicianAssignment)
            .query()
            .with_only_columns(TechnicianAssignment, User.id, User.display_name)
            .join(
                TechnicianProfile,
                TechnicianProfile.id == TechnicianAssignment.technician_profile_id,
            )
            .join(User, User.id == TechnicianProfile.user_id)
            .where(*filters)
            .order_by(TechnicianAssignment.created_at, TechnicianAssignment.id)
            .execution_options(populate_existing=True)
        )
        return [
            AssignmentRecord(
                id=row.id,
                work_order_id=row.work_order_id,
                technician_id=row.technician_profile_id,
                technician_user_id=user_id,
                technician_name=name,
                status=row.status,
                assigned_at=row.assigned_at,
                started_at=row.started_at,
                completed_at=row.completed_at,
            )
            for row, user_id, name in rows
        ]

    def open_assignment(self, work_order_id: UUID) -> AssignmentRecord | None:
        found = self._assignments(
            TechnicianAssignment.work_order_id == work_order_id,
            TechnicianAssignment.status.in_(OPEN_ASSIGNMENTS),
        )
        return found[0] if found else None

    def open_assignments(self, work_order_ids: Collection[UUID]) -> Mapping[UUID, AssignmentRecord]:
        found = self._assignments(
            TechnicianAssignment.work_order_id.in_(work_order_ids),
            TechnicianAssignment.status.in_(OPEN_ASSIGNMENTS),
        )
        return {one.work_order_id: one for one in found}

    def assignment(self, assignment_id: UUID) -> AssignmentRecord:
        found = self._assignments(TechnicianAssignment.id == assignment_id)
        if not found:
            raise NotFoundError()
        return found[0]

    def assignments(self, work_order_id: UUID) -> Sequence[AssignmentRecord]:
        return self._assignments(TechnicianAssignment.work_order_id == work_order_id)

    def insert_assignment(self, values: Mapping[str, object]) -> AssignmentRecord:
        row = self._rows(TechnicianAssignment).add(
            TechnicianAssignment(
                **values,
                proposed_by_type=self._actor.actor_type,
                proposed_by_user_id=self._actor.user_id,
            )
        )
        return self._assignments(TechnicianAssignment.id == row.id)[0]

    def change_assignment_status(
        self, assignment_id: UUID, status: AssignmentStatus, values: Mapping[str, object]
    ) -> AssignmentRecord:
        row = self._rows(TechnicianAssignment).get(assignment_id)
        for field, value in {**values, "status": status}.items():
            setattr(row, field, value)
        self._session.flush()
        return self._assignments(TechnicianAssignment.id == assignment_id)[0]

    # --- Updates --------------------------------------------------------------------------

    def add_update(self, work_order_id: UUID, update: NewWorkUpdate) -> WorkUpdateRecord:
        row = self._rows(WorkOrderUpdate).add(
            WorkOrderUpdate(
                work_order_id=work_order_id,
                author_user_id=self._author(),
                update_type=update.update_type,
                description=update.description,
                value=update.value,
                unit=update.unit,
                observed_at=update.observed_at,
            )
        )
        return self._updates(WorkOrderUpdate.id == row.id)[0]

    def updates(self, work_order_id: UUID) -> Sequence[WorkUpdateRecord]:
        return self._updates(WorkOrderUpdate.work_order_id == work_order_id)

    def _updates(self, *filters: Any) -> Sequence[WorkUpdateRecord]:
        rows = self._session.execute(
            self._rows(WorkOrderUpdate)
            .query()
            .with_only_columns(WorkOrderUpdate, User.display_name)
            .join(User, User.id == WorkOrderUpdate.author_user_id)
            .where(*filters)
            .order_by(WorkOrderUpdate.created_at, WorkOrderUpdate.id)
        )
        return [
            WorkUpdateRecord(
                id=row.id,
                update_type=row.update_type,
                description=row.description,
                value=row.value,
                unit=row.unit,
                observed_at=row.observed_at,
                author_name=name,
                created_at=row.created_at,
            )
            for row, name in rows
        ]

    # --- Blockers -------------------------------------------------------------------------

    def add_blocker(
        self, work_order_id: UUID, reason: BlockerReason, description: str
    ) -> BlockerRecord:
        row = self._rows(WorkOrderBlocker).add(
            WorkOrderBlocker(
                work_order_id=work_order_id,
                reason=reason,
                description=description,
                reported_by_user_id=self._author(),
            )
        )
        ((_, blocker),) = self._blockers(WorkOrderBlocker.id == row.id)
        return blocker

    def end_blocker(self, work_order_id: UUID, how: BlockerEnd) -> BlockerRecord | None:
        row = self._session.scalars(
            self._rows(WorkOrderBlocker)
            .query()
            .where(
                WorkOrderBlocker.work_order_id == work_order_id,
                WorkOrderBlocker.ended_at.is_(None),
            )
        ).one_or_none()
        if row is None:
            return None
        row.ended_at, row.ended_how = datetime.now(UTC), how
        row.ended_by_user_id = self._actor.user_id
        self._session.flush()
        ((_, blocker),) = self._blockers(WorkOrderBlocker.id == row.id)
        return blocker

    def open_blocker(self, work_order_id: UUID) -> BlockerRecord | None:
        return self.open_blockers([work_order_id]).get(work_order_id)

    def open_blockers(self, work_order_ids: Collection[UUID]) -> Mapping[UUID, BlockerRecord]:
        return dict(
            self._blockers(
                WorkOrderBlocker.work_order_id.in_(work_order_ids),
                WorkOrderBlocker.ended_at.is_(None),
            )
        )

    def blockers(self, work_order_id: UUID) -> Sequence[BlockerRecord]:
        found = self._blockers(WorkOrderBlocker.work_order_id == work_order_id)
        return [blocker for _, blocker in found]

    def _blockers(self, *filters: Any) -> Sequence[tuple[UUID, BlockerRecord]]:
        """Each with the ID of its work order, oldest first."""
        ender = aliased(User)
        rows = self._session.execute(
            self._rows(WorkOrderBlocker)
            .query()
            .with_only_columns(WorkOrderBlocker, User.display_name, ender.display_name)
            .join(User, User.id == WorkOrderBlocker.reported_by_user_id)
            .outerjoin(ender, ender.id == WorkOrderBlocker.ended_by_user_id)
            .where(*filters)
            .order_by(WorkOrderBlocker.created_at, WorkOrderBlocker.id)
        )
        return [
            (
                row.work_order_id,
                BlockerRecord(
                    id=row.id,
                    reason=row.reason,
                    description=row.description,
                    reported_by=reporter,
                    reported_at=row.created_at,
                    ended_at=row.ended_at,
                    ended_how=row.ended_how,
                    ended_by=ended_by,
                ),
            )
            for row, reporter, ended_by in rows
        ]

    # --- Reports --------------------------------------------------------------------------

    def add_submission(
        self,
        work_order_id: UUID,
        content: CompletionContent,
        *,
        missing_fields: Sequence[str],
        evidence_ids: Sequence[UUID] = (),
    ) -> SubmissionRecord:
        # The caller holds the lock on the complaint.
        last = self._session.scalar(
            select(func.max(CompletionSubmission.version)).where(
                CompletionSubmission.organization_id == self._actor.organization_id,
                CompletionSubmission.work_order_id == work_order_id,
            )
        )
        row = self._rows(CompletionSubmission).add(
            CompletionSubmission(
                work_order_id=work_order_id,
                version=(last or 0) + 1,
                submitted_by_user_id=self._author(),
                work_performed=list(content.work_performed),
                observations=list(content.observations),
                parts_used=list(content.parts_used),
                outcome=content.outcome,
                outcome_explanation=content.outcome_explanation,
                technician_notes=content.technician_notes,
                evidence_item_ids=[str(evidence_id) for evidence_id in evidence_ids],
                validation_result=ValidationResult.INCOMPLETE
                if missing_fields
                else ValidationResult.COMPLETE,
                missing_fields=list(missing_fields),
            )
        )
        return self.submission(row.id)

    def submission(self, submission_id: UUID) -> SubmissionRecord:
        self._rows(CompletionSubmission).get(submission_id)
        return self._submissions(CompletionSubmission.id == submission_id)[0]

    def submissions(self, work_order_id: UUID) -> Sequence[SubmissionRecord]:
        return self._submissions(CompletionSubmission.work_order_id == work_order_id)

    def latest_submissions(
        self, work_order_ids: Collection[UUID]
    ) -> Mapping[UUID, SubmissionRecord]:
        # By version, so the last one of each work order stays.
        found = self._submissions(CompletionSubmission.work_order_id.in_(work_order_ids))
        return {one.work_order_id: one for one in found}

    def latest_submission(self, work_order_id: UUID) -> SubmissionRecord | None:
        found = self.submissions(work_order_id)
        return found[-1] if found else None

    def _submissions(self, *filters: Any) -> Sequence[SubmissionRecord]:
        rows = self._session.execute(
            self._rows(CompletionSubmission)
            .query()
            .with_only_columns(CompletionSubmission, User.display_name)
            .join(User, User.id == CompletionSubmission.submitted_by_user_id)
            .where(*filters)
            .order_by(CompletionSubmission.version)
        )
        return [
            SubmissionRecord(
                id=row.id,
                work_order_id=row.work_order_id,
                version=row.version,
                content=CompletionContent(
                    work_performed=tuple(row.work_performed),
                    observations=tuple(row.observations),
                    parts_used=tuple(row.parts_used),
                    outcome=row.outcome,
                    outcome_explanation=row.outcome_explanation,
                    technician_notes=row.technician_notes,
                ),
                validation_result=row.validation_result,
                missing_fields=tuple(row.missing_fields),
                submitted_by_user_id=row.submitted_by_user_id,
                submitted_by=name,
                created_at=row.created_at,
            )
            for row, name in rows
        ]
