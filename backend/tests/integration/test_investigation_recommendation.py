"""Investigation, ranking, the cap, and manual selection (Phase 7 Part C; ADR 0011 7 to 12).

The investigation is the plain one (``INVESTIGATION_MODEL=off``): no model is asked here.
"""

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.investigations.steps import RecommendTechnicians, RecordInvestigation
from app.application.reviews.assignment_decisions import RejectAssignment
from app.application.workflow_runs.ports import Fence
from app.common.exceptions import (
    ComplaintStateError,
    ManualSelectionRequiredError,
    WorkflowLeaseLostError,
)
from app.domain.approvals.enums import ApprovalType
from app.domain.complaints.enums import ComplaintStatus
from app.domain.organizations.enums import Role
from app.domain.technicians.enums import TechnicianStatus
from app.domain.work_orders.enums import WorkOrderStatus
from app.domain.workflows.investigation import (
    Confidence,
    Finding,
    Findings,
    InvestigationOutcome,
    InvestigationStatus,
    Usage,
)
from app.infrastructure.database.models import (
    ApprovalRequest,
    AuditEvent,
    Complaint,
    InvestigationReport,
    TechnicianRecommendation,
)
from app.infrastructure.repositories.runs import SqlRunDirectory
from app.workflows.lifecycle import Stage, review_key
from tests.integration.signin import error_code
from tests.integration.test_intake import Http, key, make_intake
from tests.integration.test_work import Work
from tests.integration.world import World

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
C = ComplaintStatus
W = WorkOrderStatus


@pytest.fixture
def work(session_factory: Factory, org_a: World) -> Work:
    return Work(make_intake(session_factory, org_a))


@pytest.fixture
def http(signed_in_app: Any, org_a: World) -> Http:
    return Http(signed_in_app, org_a)


def _rows(work: Work, model: Any, complaint_id: UUID) -> list[Any]:
    with work.session_factory() as session:
        return list(
            session.scalars(
                select(model).where(model.complaint_id == complaint_id).order_by(model.version)
            )
        )


def _assignment_reviews(work: Work, complaint_id: UUID) -> list[ApprovalRequest]:
    return [
        review
        for review in _rows(work, ApprovalRequest, complaint_id)
        if review.approval_type is ApprovalType.ASSIGNMENT_REVIEW
    ]


def _reject(work: Work, complaint_id: UUID, comment: str) -> None:
    work.decide(RejectAssignment, complaint_id, comment)
    work.play()


# --- The way to the assignment review -----------------------------------------------------


def test_an_approved_complaint_is_investigated_and_its_technicians_ranked(work: Work) -> None:
    complaint_id = work.approved()
    order = work.order(complaint_id).id

    (report,) = _rows(work, InvestigationReport, complaint_id)
    assert (report.status, report.reason, report.work_order_id) == (
        InvestigationStatus.PLAIN,
        None,
        order,
    )
    assert report.summary.endswith("Automatic investigation is off.")
    assert report.workflow_run_id == work.run(complaint_id).id
    assert (report.searches, report.model_calls, report.input_tokens) == (0, 0, 0)

    (recommendation,) = _rows(work, TechnicianRecommendation, complaint_id)
    assert recommendation.investigation_report_id == report.id
    assert recommendation.ranking_version == "rules-1"
    (candidate,) = recommendation.candidates
    assert (candidate["technician_id"], candidate["rank"]) == (str(work.technician_id), 1)
    assert {"code": "open_jobs", "count": 0} in candidate["reasons"]
    assert candidate["snapshot"]["open_jobs"] == 0
    assert recommendation.feedback == []

    (review,) = _assignment_reviews(work, complaint_id)
    assert (review.recommendation_id, review.attempt, review.manual_selection) == (
        recommendation.id,
        1,
        False,
    )
    run = work.run(complaint_id)
    assert (run.current_stage, run.waiting_for) == (
        Stage.ASSIGNMENT_REVIEW,
        review_key(review.id),
    )
    with work.session_factory() as session:
        actions = set(
            session.scalars(select(AuditEvent.action).where(AuditEvent.resource_id == order))
        )
    assert {"investigation.recorded", "recommendation.recorded"} <= actions


def test_nobody_eligible_gives_a_recommendation_with_the_reasons(work: Work) -> None:
    work.change_technician(status=TechnicianStatus.INACTIVE)
    complaint_id = work.approved()

    (recommendation,) = _rows(work, TechnicianRecommendation, complaint_id)
    assert recommendation.candidates == []
    assert recommendation.ineligible_counts == {"technician_inactive": 1}
    (review,) = _assignment_reviews(work, complaint_id)
    assert review.recommendation_id == recommendation.id


# --- The cap ------------------------------------------------------------------------------


def test_after_three_rejections_the_admin_must_choose(work: Work) -> None:
    complaint_id = work.approved()
    for n in range(1, 4):
        _reject(work, complaint_id, f"Not this time ({n}).")

    reviews = _assignment_reviews(work, complaint_id)
    assert [(r.attempt, r.manual_selection) for r in reviews] == [
        (1, False),
        (2, False),
        (3, False),
        (4, True),
    ]
    # One investigation for the work order; a recommendation for each review.
    assert len(_rows(work, InvestigationReport, complaint_id)) == 1
    recommendations = _rows(work, TechnicianRecommendation, complaint_id)
    assert [r.id for r in recommendations] == [r.recommendation_id for r in reviews]
    assert recommendations[-1].feedback == [f"Not this time ({n})." for n in range(1, 4)]

    with pytest.raises(ManualSelectionRequiredError):
        work.decide(RejectAssignment, complaint_id, "And again.")
    assert work.status(complaint_id) == (C.PENDING_ASSIGNMENT_APPROVAL, W.CREATED)

    work.assign(complaint_id)
    work.play()
    assert work.status(complaint_id) == (C.ASSIGNED, W.ASSIGNED)


def test_a_release_starts_the_count_again(work: Work) -> None:
    complaint_id = work.approved()
    _reject(work, complaint_id, "Somebody closer.")
    _reject(work, complaint_id, "Still not.")
    work.assign(complaint_id)
    work.play()

    work.release(complaint_id)
    work.play()

    reviews = _assignment_reviews(work, complaint_id)
    assert [r.attempt for r in reviews] == [1, 2, 3, 1]
    assert _rows(work, TechnicianRecommendation, complaint_id)[-1].feedback == []
    # The release went back to the recommendation, not to a new investigation.
    assert len(_rows(work, InvestigationReport, complaint_id)) == 1


# --- The steps ----------------------------------------------------------------------------


def _outcome() -> InvestigationOutcome:
    return InvestigationOutcome(
        status=InvestigationStatus.COMPLETED,
        summary="The fan is blocked.",
        findings=Findings(
            hypotheses=(Finding("Blocked fan.", ("ev-1",)),),
            safety_cautions=(Finding("Power off first."),),
            confidence=Confidence.HIGH,
        ),
        evidence=({"evidence_id": "ev-1", "document_title": "Manual"},),
        usage=Usage(searches=2, model_calls=3, input_tokens=700, output_tokens=50, model="fake"),
    )


def test_a_report_is_saved_once_and_read_back_as_it_was(work: Work) -> None:
    complaint_id = work.approved()
    order = work.order(complaint_id).id
    # The complaint waits for the admin: the records have moved on, and nothing is saved.
    with pytest.raises(ComplaintStateError):
        RecordInvestigation(work.uow).execute(
            work.workflow, order, _outcome(), run_id=None, idempotency_key=key()
        )

    # Back where the step runs.
    with work.session_factory.begin() as session:
        session.get_one(Complaint, complaint_id).status = C.INVESTIGATION_IN_PROGRESS

    first = key()
    saved = RecordInvestigation(work.uow).execute(
        work.workflow, order, _outcome(), run_id=None, idempotency_key=first
    )
    again = RecordInvestigation(work.uow).execute(
        work.workflow, order, _outcome(), run_id=None, idempotency_key=first
    )
    assert saved == again
    with work.uow(work.workflow) as uow:
        report = uow.artifacts.investigation_for(order)
    assert report is not None
    assert report.id == saved and report.version == 2
    assert report.findings == _outcome().findings
    assert report.evidence == ({"evidence_id": "ev-1", "document_title": "Manual"},)
    assert report.usage == _outcome().usage

    # Its tokens count against the server's limit, also in the chat's count.
    directory = SqlRunDirectory(work.session_factory)
    assert directory.server_tokens_today() >= 750
    assert directory.tokens_today(uuid4()).everybody >= 750

    # A worker without the lease writes nothing.
    stale = Fence(run_id=work.run(complaint_id).id, token=999)
    with pytest.raises(WorkflowLeaseLostError):
        RecommendTechnicians(work.uow).execute(
            work.workflow,
            order,
            investigation_report_id=saved,
            idempotency_key=key(),
            fence=stale,
        )


# --- HTTP ---------------------------------------------------------------------------------


def test_the_review_screen_shows_rank_investigation_and_attempt(http: Http, work: Work) -> None:
    complaint_id = work.approved()
    for n in range(3):
        _reject(work, complaint_id, f"No ({n}).")

    (pending,) = http(Role.ADMIN, "/reviews/pending?type=assignment").json()["items"]
    review = f"/reviews/{pending['review_id']}"
    details = http(Role.ADMIN, review).json()
    (candidate,) = details["technicians"]["eligible"]
    assert candidate["rank"] == 1
    assert {"code": "open_jobs", "count": 0} in candidate["rank_reasons"]
    assert details["investigation"]["status"] == "plain"
    assert details["investigation"]["summary"].endswith("Automatic investigation is off.")
    assert details["attempt"] == {"number": 4, "of": 3}
    assert details["manual_selection"] is True
    assert details["allowed_actions"] == ["approve"]

    body = {"decision": "reject", "expected_version": details["version"], "comment": "No."}
    refused = http(Role.ADMIN, f"{review}/assignment-decision", body)
    assert error_code(refused) == (409, "MANUAL_SELECTION_REQUIRED")

    # A complaint review has neither.
    other = work.intake.create(confirm_not_duplicate=True).complaint_id
    work.play()
    plain = http(Role.ADMIN, f"/reviews/{work.review(other, ApprovalType.COMPLAINT_REVIEW).id}")
    assert (plain.json()["attempt"], plain.json()["investigation"]) == (None, None)
    assert plain.json()["manual_selection"] is False
