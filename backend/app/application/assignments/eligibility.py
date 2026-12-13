"""``find_eligible_technicians``: the facts from the database, the rules from the domain.

The assignment review shows the result, and saving an assignment runs it again for the chosen
technician. Phase 7 ranks only the people it returns.
"""

from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from app.application.ports import UnitOfWork
from app.domain.technicians.eligibility import EligibilityResult, JobRequirements, find_eligible


def find_eligible_technicians(
    uow: UnitOfWork,
    job: JobRequirements,
    *,
    now: datetime,
    technician_ids: Iterable[UUID] | None = None,
) -> EligibilityResult:
    facts = uow.technicians.facts(now=now, technician_ids=technician_ids)
    return find_eligible(facts, job, now=now)
