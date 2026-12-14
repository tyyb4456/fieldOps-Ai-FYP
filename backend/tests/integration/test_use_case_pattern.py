"""The whole path, HTTP to PostgreSQL, with a use case that exists only here.

Product use cases start in Phase 3. This one shows the pattern they follow and
proves that organization and actor come only from the trusted context.
"""

from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.dependencies.context import CurrentActor, UnitOfWorkFactoryDep, get_actor_context
from app.application.context import ActorContext
from app.application.permissions import Permission
from app.application.ports import UnitOfWorkFactory
from app.common.exceptions import InvalidTransitionError
from app.config import Settings
from app.domain.complaints.enums import ComplaintStatus
from app.infrastructure.database.models import AuditEvent, Complaint, OutboxEvent
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from app.main import create_app
from tests.integration.world import World

pytestmark = pytest.mark.integration


class RenameBody(BaseModel):
    summary: str


class SetSummary:
    def __init__(self, open_unit_of_work: UnitOfWorkFactory) -> None:
        self._open_unit_of_work = open_unit_of_work

    def execute(self, actor: ActorContext, complaint_id: UUID, summary: str) -> UUID:
        actor.require(Permission.COMPLAINT_READ_ALL)
        with self._open_unit_of_work(actor) as uow:
            assert isinstance(uow, SqlUnitOfWork)
            complaint = uow.repository(Complaint).get(complaint_id, for_update=True)
            if complaint.status is not ComplaintStatus.PENDING_ADMIN_REVIEW:
                raise InvalidTransitionError(details={"current_status": complaint.status})
            complaint.summary = summary
            uow.audit.record(
                action="complaint.summarized", resource_type="complaint", resource_id=complaint.id
            )
            uow.outbox.add(
                event_type="ComplaintSummarized",
                aggregate_type="complaint",
                aggregate_id=complaint.id,
                payload={"complaint_id": str(complaint.id)},
            )
            uow.commit()
        return complaint.id


@pytest.fixture
def app(db_settings: Settings) -> FastAPI:
    app = create_app(db_settings)

    @app.put("/complaints/{complaint_id}/summary")
    def set_summary(
        complaint_id: UUID, body: RenameBody, actor: CurrentActor, uow: UnitOfWorkFactoryDep
    ) -> dict[str, UUID]:
        return {"id": SetSummary(uow).execute(actor, complaint_id, body.summary)}

    return app


def _put(app: FastAPI, complaint_id: UUID, **extra: object) -> tuple[int, dict[str, object]]:
    with TestClient(app) as client:
        response = client.put(
            f"/complaints/{complaint_id}/summary",
            json={"summary": "Leaking pump", **extra},
            headers={"X-Organization-Id": str(extra.get("organization_id", ""))},
        )
    body: dict[str, object] = response.json()
    return response.status_code, body


def _as(app: FastAPI, actor: ActorContext) -> None:
    app.dependency_overrides[get_actor_context] = lambda: actor


def _error_code(body: dict[str, object]) -> object:
    error = body["error"]
    assert isinstance(error, dict)
    return error["code"]


def test_without_a_token_nobody_gets_in(app: FastAPI, org_a: World) -> None:
    status, body = _put(app, org_a.ids[Complaint])

    assert (status, _error_code(body)) == (401, "AUTHENTICATION_REQUIRED")


def test_success_writes_the_change_audit_and_event(
    app: FastAPI, org_a: World, session_factory: sessionmaker[Session]
) -> None:
    _as(app, org_a.actor(Permission.COMPLAINT_READ_ALL))
    complaint_id = org_a.ids[Complaint]

    assert _put(app, complaint_id)[0] == 200

    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        assert uow.repository(Complaint).get(complaint_id).summary == "Leaking pump"
        audit = uow.session.scalars(
            select(AuditEvent).where(AuditEvent.action == "complaint.summarized")
        ).one()
        assert audit.actor_id == org_a.admin_id
        assert uow.session.scalars(
            select(OutboxEvent).where(OutboxEvent.event_type == "ComplaintSummarized")
        ).one()


def test_missing_permission_is_403(app: FastAPI, org_a: World) -> None:
    _as(app, org_a.actor(Permission.COMPLAINT_READ_OWN))

    status, body = _put(app, org_a.ids[Complaint])

    assert (status, _error_code(body)) == (403, "PERMISSION_DENIED")


def test_another_organizations_complaint_looks_missing(
    app: FastAPI, org_a: World, org_b: World, session_factory: sessionmaker[Session]
) -> None:
    """Naming the other organization in the body and header changes nothing."""
    _as(app, org_a.actor(Permission.COMPLAINT_READ_ALL))
    foreign = org_b.ids[Complaint]

    status, body = _put(
        app, foreign, organization_id=str(org_b.organization_id), actor_id=str(org_b.admin_id)
    )

    assert (status, _error_code(body)) == (404, "NOT_FOUND")
    with SqlUnitOfWork(session_factory, org_b.actor()) as uow:
        assert uow.repository(Complaint).get(foreign).summary is None


def test_wrong_state_is_409_with_the_current_status(
    app: FastAPI, org_a: World, session_factory: sessionmaker[Session]
) -> None:
    with SqlUnitOfWork(session_factory, org_a.actor()) as uow:
        uow.repository(Complaint).get(org_a.ids[Complaint]).status = ComplaintStatus.REJECTED
        uow.commit()
    _as(app, org_a.actor(Permission.COMPLAINT_READ_ALL))

    status, body = _put(app, org_a.ids[Complaint])

    assert status == 409
    error = body["error"]
    assert isinstance(error, dict)
    assert error["details"] == {"current_status": "rejected"}


def test_database_outage_is_503_without_details(org_a: World) -> None:
    settings = Settings(
        database_url=SecretStr("postgresql+psycopg://leaky:leaky@localhost:1/x"), _env_file=None
    )
    broken = create_app(settings)

    @broken.get("/complaints")
    def read(uow: UnitOfWorkFactoryDep) -> None:
        with uow(org_a.actor()) as unit:
            assert isinstance(unit, SqlUnitOfWork)
            unit.repository(Complaint).list()

    with TestClient(broken) as client:
        response = client.get("/complaints")
        ready = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert "leaky" not in response.text
    assert ready.status_code == 503
    assert ready.json()["checks"]["database"] == "failed"


def test_ready_with_real_services(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    # The other tests have no Redis, so that they reach no worker. This one only says hello.
    url = Settings(_env_file=None).redis_url
    monkeypatch.setattr(
        app.state, "settings", app.state.settings.model_copy(update={"redis_url": url})
    )
    with TestClient(app) as client:
        response = client.get("/health/ready")

    assert response.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}
