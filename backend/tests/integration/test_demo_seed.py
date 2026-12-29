"""``seed-demo`` and ``demo-lifecycle``: repeatable, only in the demo organization, and quiet."""

from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from pydantic import SecretStr
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.assignments.eligibility import find_eligible_technicians
from app.application.context import ActorContext
from app.application.setup.common import Change
from app.commands.__main__ import run
from app.commands.demo import DEMO_EMAILS, DEMO_ORGANIZATION, seed_demo
from app.commands.demo_lifecycle import STORIES, play_stories
from app.common.exceptions import ConflictError
from app.common.types import ActionSource, ActorType
from app.config import AppEnv, Settings
from app.domain.assets.enums import SkillRequirement
from app.domain.complaints.enums import ClosedBy, ComplaintStatus
from app.domain.organizations.enums import InvitationStatus, MembershipStatus, UserStatus
from app.domain.technicians.eligibility import Ineligibility, JobRequirements, JobSkill
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.database.base import Base
from app.infrastructure.database.engine import build_engine, build_session_factory
from app.infrastructure.database.models import (
    Asset,
    Complaint,
    CustomerAccountMember,
    Organization,
    OrganizationMember,
    OutboxEvent,
    ServiceRegion,
    Skill,
    TechnicianProfile,
    TechnicianTimeOff,
    User,
    UserInvitation,
)
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from app.infrastructure.outbox.dispatcher import EventHandler
from app.workers.workflow import WorkflowRuntime, direct_workflow_handlers
from tests.integration.databases import alembic_config, temporary_database
from tests.integration.world import build_world

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]


@pytest.fixture(scope="module")
def own_settings() -> Iterator[Settings]:
    """The demo organization has a fixed name, so these tests use a database of their own.
    The settings hold no Clerk keys."""
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        settings = Settings(app_env=AppEnv.TEST, database_url=SecretStr(url), _env_file=None)
        setup_checkpointer(settings)
        yield settings


@pytest.fixture
def factory(own_settings: Settings) -> Iterator[Factory]:
    """Empty at the start of each test."""
    engine: Engine = build_engine(own_settings)
    with engine.begin() as connection:
        names = ", ".join(table.name for table in Base.metadata.sorted_tables)
        # The database refuses this for audit entries, also here (migration 0036). Without its
        # triggers only this transaction can do it, and only as a superuser.
        connection.exec_driver_sql("SET LOCAL session_replication_role = replica")
        connection.exec_driver_sql(f"TRUNCATE {names}")
    yield build_session_factory(engine)
    engine.dispose()


@pytest.fixture
def workflow(own_settings: Settings, factory: Factory) -> Iterator[Mapping[str, EventHandler]]:
    """The lifecycle graph, in this process."""
    runtime = WorkflowRuntime.build(own_settings, factory)
    yield direct_workflow_handlers(runtime)
    runtime.checkpoints.close()


def _contents(factory: Factory) -> dict[str, list[str]]:
    with factory() as session:
        return {
            table.name: sorted(repr(row) for row in session.execute(select(table)))
            for table in Base.metadata.sorted_tables
        }


def _demo_rows(factory: Factory, model: Any) -> list[Any]:
    with factory() as session:
        demo = select(Organization.id).where(Organization.name == DEMO_ORGANIZATION)
        return list(session.scalars(select(model).where(model.organization_id.in_(demo))))


def test_it_creates_a_complete_organization_without_clerk_or_email(
    own_settings: Settings, factory: Factory, capsys: pytest.CaptureFixture[str]
) -> None:
    assert own_settings.clerk_secret_key is None

    assert run(["seed-demo"], settings=own_settings) == 0

    assert DEMO_ORGANIZATION in capsys.readouterr().out
    assert len(_demo_rows(factory, TechnicianProfile)) == 5
    assert len(_demo_rows(factory, Asset)) == 4
    members = _demo_rows(factory, OrganizationMember) + _demo_rows(factory, CustomerAccountMember)
    assert len(members) == 9
    assert {member.status for member in members} == {MembershipStatus.ACTIVE}
    with factory() as session:
        users = session.scalars(select(User)).all()
    assert {user.email for user in users} == DEMO_EMAILS
    assert {(user.status, user.clerk_user_id) for user in users} == {(UserStatus.ACTIVE, None)}
    # Nothing is left that a later command or worker could send.
    (invitation,) = _demo_rows(factory, UserInvitation)
    assert (invitation.status, invitation.sent_at) == (InvitationStatus.REVOKED, None)
    assert not _demo_rows(factory, OutboxEvent)


def test_a_second_run_changes_nothing(factory: Factory) -> None:
    first = seed_demo(factory)
    before = _contents(factory)

    second = seed_demo(factory)

    assert second.organization_id == first.organization_id
    assert set(second.changes) == {Change.UNCHANGED}
    assert _contents(factory) == before


def test_a_run_after_a_crash_finishes_the_work(
    factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(*args: object) -> None:
        raise RuntimeError("the computer was switched off")

    with monkeypatch.context() as patch:
        patch.setattr("app.commands.demo.UpsertContact", crash)
        with pytest.raises(RuntimeError):
            seed_demo(factory)
    seed_demo(factory)

    assert len(_demo_rows(factory, Asset)) == 4
    assert len(_demo_rows(factory, CustomerAccountMember)) == 3
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(Organization)) == 1


def test_other_organizations_are_not_touched(factory: Factory) -> None:
    world = build_world(factory)
    before = _contents(factory)

    seed_demo(factory)

    after = _contents(factory)
    for table in Base.metadata.sorted_tables:
        # Old rows are the same, and the other organization got no new ones.
        assert set(before[table.name]) <= set(after[table.name]), table.name
        if "organization_id" in table.c:
            rows = (
                select(func.count())
                .select_from(table)
                .where(table.c.organization_id == world.organization_id)
            )
            with factory() as session:
                assert session.scalar(rows) == len(before[table.name]), table.name


def test_an_organization_that_only_has_the_same_name_is_left_alone(
    own_settings: Settings, factory: Factory, capsys: pytest.CaptureFixture[str]
) -> None:
    with factory.begin() as session:
        session.add(Organization(name=DEMO_ORGANIZATION.upper()))
    before = _contents(factory)

    with pytest.raises(ConflictError):
        seed_demo(factory)
    assert run(["seed-demo"], settings=own_settings) == 1

    assert "not the demo" in capsys.readouterr().err
    assert _contents(factory) == before


def test_production_is_refused_before_the_database_is_opened(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def never(*args: object) -> None:
        raise AssertionError("the database was opened")

    monkeypatch.setattr("app.commands.__main__.build_engine", never)
    production = Settings(
        app_env=AppEnv.PRODUCTION,
        database_url=SecretStr(
            "postgresql+psycopg://nobody:a-made-up-password@unreachable.invalid/none"
        ),
        redis_url=SecretStr("redis://:a-made-up-password@unreachable.invalid/0"),
        clerk_issuer="https://clerk.example.test",
        clerk_jwks_url="https://clerk.example.test/jwks",
        clerk_secret_key=SecretStr("not-a-key"),
        frontend_url="https://app.example.test",
        clerk_authorized_parties=["https://app.example.test"],
        cors_allowed_origins=["https://app.example.test"],
        storage_folder=tmp_path,
        _env_file=None,
    )

    for command_name in ("seed-demo", "demo-lifecycle"):
        assert run([command_name], settings=production) == 1
        assert "not for production" in capsys.readouterr().err


def test_the_stories_play_from_start_to_end(
    own_settings: Settings, factory: Factory, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(["demo-lifecycle"], settings=own_settings) == 0
    assert run(["demo-lifecycle", "--story", "fixed"], settings=own_settings) == 0

    complaints = sorted(_demo_rows(factory, Complaint), key=lambda row: row.created_at)
    assert [(row.status, row.closed_by, row.reopen_count) for row in complaints] == [
        (ComplaintStatus.COMPLETED, ClosedBy.CUSTOMER, 0),
        (ComplaintStatus.COMPLETED, ClosedBy.SYSTEM_TIMEOUT, 1),
        (ComplaintStatus.CANCELLED, None, 0),
        (ComplaintStatus.COMPLETED, ClosedBy.CUSTOMER, 0),
    ]
    shown = capsys.readouterr().out
    for status in ("pending_assignment_approval", "awaiting_customer_confirmation", "cancelled"):
        assert status in shown


def test_the_stories_touch_only_the_demo(
    factory: Factory, workflow: Mapping[str, EventHandler]
) -> None:
    """The other organization has an event that waits. It is not ours to handle."""
    world = build_world(factory)
    before = _contents(factory)

    play_stories(factory, list(STORIES), workflow)

    after = _contents(factory)
    for table in Base.metadata.sorted_tables:
        assert set(before[table.name]) <= set(after[table.name]), table.name
        if "organization_id" in table.c:
            with factory() as session:
                found = session.scalar(
                    select(func.count())
                    .select_from(table)
                    .where(table.c.organization_id == world.organization_id)
                )
            assert found == len(before[table.name]), table.name


def test_a_story_can_wait_before_each_step(
    factory: Factory, workflow: Mapping[str, EventHandler]
) -> None:
    steps: list[None] = []

    play_stories(factory, ["cancelled"], workflow, before_step=lambda: steps.append(None))

    assert len(steps) == 6


def _who_can_do(factory: Factory, skill_code: str, region_code: str) -> dict[str, tuple[str, ...]]:
    """Name of each technician and the reasons against them. No reasons: eligible."""
    organization_id = seed_demo(factory).organization_id
    skill = next(row for row in _demo_rows(factory, Skill) if row.code == skill_code)
    region = next(row for row in _demo_rows(factory, ServiceRegion) if row.code == region_code)
    actor = ActorContext(
        actor_type=ActorType.SYSTEM, organization_id=organization_id, source=ActionSource.COMMAND
    )
    job = JobRequirements(
        skills=(JobSkill(skill.id, skill.code, SkillRequirement.REQUIRED),), region_id=region.id
    )
    with SqlUnitOfWork(factory, actor) as uow:
        result = find_eligible_technicians(uow, job, now=datetime.now(UTC))
    return {a.name: a.reasons for a in (*result.eligible, *result.not_eligible)}


def test_the_demo_shows_different_reasons(factory: Factory) -> None:
    assert _who_can_do(factory, "HVAC", "NORTH") == {
        "Amir Raza": (),
        "Bilal Ahmed": (),
        "Deniz Kaya": (),
        "Carla Gomez": (Ineligibility.MISSING_SKILL, Ineligibility.REGION_NOT_COVERED),
        "Emma Olsen": (Ineligibility.ON_TIME_OFF,),
    }
    assert _who_can_do(factory, "ELECTRICAL", "SOUTH")["Bilal Ahmed"] == (
        Ineligibility.EXPIRED_SKILL,
    )


def test_a_run_after_the_leave_has_ended_adds_a_new_one(factory: Factory) -> None:
    today = datetime.now(UTC)
    seed_demo(factory, now=today)
    seed_demo(factory, now=today + timedelta(days=5))
    assert len(_demo_rows(factory, TechnicianTimeOff)) == 1

    seed_demo(factory, now=today + timedelta(days=20))

    assert len(_demo_rows(factory, TechnicianTimeOff)) == 2
