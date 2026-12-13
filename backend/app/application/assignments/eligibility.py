"""``find_eligible_technicians``: the facts from the database, the rules from the domain.

The assignment review shows the result, and saving an assignment runs it again for the chosen
technician. Phase 7 ranks only the people it returns.
"""

from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from app.application.complaints.ports import ComplaintRecord
from app.application.ports import UnitOfWork
from app.application.work_orders.ports import WorkOrderRecord
from app.domain.technicians.availability import Period
from app.domain.technicians.eligibility import EligibilityResult, JobRequirements, find_eligible


def job_requirements(
    uow: UnitOfWork, complaint: ComplaintRecord, work_order: WorkOrderRecord
) -> JobRequirements:
    """What the job needs now: its own skills, the region of the asset, and the planned time."""
    asset = None if complaint.asset_id is None else uow.lifecycle.find_asset(complaint.asset_id)
    start, end = work_order.scheduled_start, work_order.scheduled_end
    return JobRequirements(
        skills=uow.work.required_skills(work_order.id),
        region_id=None if asset is None else asset.service_region_id,
        window=None if start is None or end is None else Period(start, end),
    )


def find_eligible_technicians(
    uow: UnitOfWork,
    job: JobRequirements,
    *,
    now: datetime,
    technician_ids: Iterable[UUID] | None = None,
) -> EligibilityResult:
    facts = uow.technicians.facts(now=now, technician_ids=technician_ids)
    return find_eligible(facts, job, now=now)
