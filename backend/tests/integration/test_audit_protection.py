"""Nobody changes or deletes an audit entry, also not with SQL (migration 0036, ADR 0016)."""

from collections.abc import Iterator
from uuid import UUID

import pytest
from alembic import command
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from app.infrastructure.database.engine import build_session_factory
from app.infrastructure.database.models import AuditEvent, AuditReason
from app.infrastructure.database.unit_of_work import SqlUnitOfWork
from app.infrastructure.repositories.reliability import SqlAuditLog
from tests.integration.databases import alembic_config, temporary_database
from tests.integration.world import World, build_world

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
REFUSED = "audit entries cannot be changed or deleted"


@pytest.fixture
def entry(org_a: World) -> UUID:
    return org_a.ids[AuditEvent]


def _run(engine: Engine, sql: str, **values: object) -> int:
    with engine.begin() as connection:
        return connection.execute(text(sql), values).rowcount


def _row(engine: Engine, entry: UUID) -> object:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT to_jsonb(a) FROM audit_events a WHERE id = :id"), {"id": entry}
        ).scalar_one()


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE audit_events SET reason = 'x' WHERE id = :id",
        # Somebody could make it older first, and delete it then.
        "UPDATE audit_events SET created_at = now() - interval '40 months' WHERE id = :id",
        # Even when nothing is different.
        "UPDATE audit_events SET id = id WHERE id = :id",
        "DELETE FROM audit_events WHERE id = :id",
        "INSERT INTO audit_events SELECT * FROM audit_events WHERE id = :id"
        " ON CONFLICT (id) DO UPDATE SET reason = 'x'",
        "MERGE INTO audit_events a USING (SELECT CAST(:id AS uuid) AS id) b ON a.id = b.id"
        " WHEN MATCHED THEN DELETE",
    ],
)
def test_direct_sql_is_refused(db_engine: Engine, entry: UUID, sql: str) -> None:
    before = _row(db_engine, entry)
    with pytest.raises(ProgrammingError, match=REFUSED):
        _run(db_engine, sql, id=entry)
    assert _row(db_engine, entry) == before


@pytest.mark.parametrize("sql", ["TRUNCATE audit_events", "TRUNCATE organizations CASCADE"])
def test_the_table_cannot_be_emptied(db_engine: Engine, entry: UUID, sql: str) -> None:
    with pytest.raises(ProgrammingError, match=REFUSED):
        _run(db_engine, sql)
    assert _row(db_engine, entry)


def test_the_app_cannot_do_it_either(session_factory: Factory, org_a: World, entry: UUID) -> None:
    with (
        pytest.raises(ProgrammingError, match=REFUSED),
        SqlUnitOfWork(session_factory, org_a.actor()) as uow,
    ):
        uow.repository(AuditEvent).get(entry).reason = "x"
        uow.commit()


def test_nothing_that_it_points_to_takes_it_along(db_engine: Engine, entry: UUID) -> None:
    """No foreign key of the table deletes or changes a row by itself."""
    with db_engine.connect() as connection:
        rules = connection.execute(
            text(
                "SELECT confdeltype, confupdtype FROM pg_constraint"
                " WHERE conrelid = 'audit_events'::regclass AND contype = 'f'"
            )
        ).all()
    assert rules
    assert {tuple(rule) for rule in rules} == {("a", "a")}


@pytest.mark.parametrize(("months", "goes"), [(37, True), (35, False)])
def test_only_what_is_older_than_36_months_can_go(
    db_engine: Engine, org_a: World, months: int, goes: bool
) -> None:
    """For the regular job of Phase 12, Part G."""
    with db_engine.begin() as connection:
        old = connection.execute(
            text(
                "INSERT INTO audit_events (id, organization_id, actor_type, source, action,"
                " resource_type, outcome, created_at) VALUES (gen_random_uuid(), :organization,"
                " 'system', 'worker', 'test.old', 'test', 'succeeded',"
                " now() - make_interval(months => :months)) RETURNING id"
            ),
            {"organization": org_a.organization_id, "months": months},
        ).scalar_one()

    delete = "DELETE FROM audit_events WHERE id = :id"
    if goes:
        assert _run(db_engine, delete, id=old) == 1
        return
    with pytest.raises(ProgrammingError, match=REFUSED):
        _run(db_engine, delete, id=old)


@pytest.fixture
def own_database() -> Iterator[tuple[str, Engine]]:
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        engine = create_engine(url)
        yield url, engine
        engine.dispose()


def test_the_way_back_knows_no_encrypted_files(own_database: tuple[str, Engine]) -> None:
    url, engine = own_database
    build_world(build_session_factory(engine))
    _run(engine, "UPDATE evidence_items SET status = 'refused', refusal = 'encrypted'")

    command.downgrade(alembic_config(url), "0035")

    with engine.connect() as connection:
        found = connection.execute(text("SELECT status, refusal FROM evidence_items")).all()
    assert [tuple(row) for row in found] == [("refused", "file_missing")]
    # The older version has no protection.
    assert _run(engine, "UPDATE audit_events SET reason = 'x'") == 1


def test_words_of_people_are_never_a_code(session_factory: Factory, org_a: World) -> None:
    """Nobody can delete an entry for 36 months. What somebody typed is beside it (ADR 0016)."""
    with session_factory() as session:
        log = SqlAuditLog(session, org_a.actor())
        with pytest.raises(ValueError, match="no words"):
            log.record(
                action="x.y", resource_type="x", resource_id=None, code="She was not at home."
            )
        log.record(action="x.y", resource_type="x", resource_id=None, reason="She was not at home.")
        session.flush()
        entry = session.scalars(select(AuditEvent).where(AuditEvent.action == "x.y")).one()
        assert entry.reason is None
        assert session.get_one(AuditReason, entry.id).text == "She was not at home."
