"""Migrations against real, empty PostgreSQL databases."""

from collections.abc import Iterator

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError

import app.infrastructure.database.models  # noqa: F401 - registers the tables
from app.infrastructure.database.base import Base
from tests.integration.databases import alembic_config, temporary_database

pytestmark = pytest.mark.integration

# A failed task may have no organization (ADR 0011).
NOT_TENANT_SCOPED = {
    "api_minutes",
    "background_signs",
    "organizations",
    "restores",
    "retention_days",
    "retention_switch",
    "task_failures",
    "users",
}

# What PostgreSQL itself says about the schema, including check constraints and
# partial indexes, which Alembic's autogenerate does not fully compare.
_SCHEMA_QUERIES = {
    "columns": """
        SELECT table_name, column_name, data_type, character_maximum_length,
               is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name <> 'alembic_version'
    """,
    "constraints": """
        SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid)
        FROM pg_constraint
        WHERE connamespace = 'public'::regnamespace
          AND conrelid::regclass::text <> 'alembic_version'
    """,
    "indexes": """
        SELECT tablename, indexname, indexdef FROM pg_indexes
        WHERE schemaname = 'public' AND tablename <> 'alembic_version'
    """,
    "triggers": """
        SELECT tgrelid::regclass::text, tgname, pg_get_triggerdef(oid) FROM pg_trigger
        WHERE NOT tgisinternal
    """,
    "functions": """
        SELECT proname, pg_get_functiondef(p.oid) FROM pg_proc p
        WHERE pronamespace = 'public'::regnamespace AND prokind = 'f'
          AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')
    """,
}
# The models do not know these: only the migrations make them.
_ONLY_IN_MIGRATIONS = {"triggers", "functions"}


def _schema(engine: Engine) -> dict[str, set[tuple[object, ...]]]:
    with engine.connect() as connection:
        return {
            kind: {tuple(row) for row in connection.execute(text(query))}
            for kind, query in _SCHEMA_QUERIES.items()
        }


def _tables(engine: Engine) -> set[str]:
    with engine.connect() as connection:
        rows = connection.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))
        return set(rows) - {"alembic_version"}


@pytest.fixture
def database_url() -> Iterator[str]:
    with temporary_database() as url:
        yield url


@pytest.fixture
def engine(database_url: str) -> Iterator[Engine]:
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


def test_there_is_one_linear_history(database_url: str) -> None:
    script = ScriptDirectory.from_config(alembic_config(database_url))

    assert len(script.get_heads()) == 1


def test_upgrade_from_empty_creates_every_table(database_url: str, engine: Engine) -> None:
    assert _tables(engine) == set()

    command.upgrade(alembic_config(database_url), "head")

    assert _tables(engine) == set(Base.metadata.tables)


def test_each_migration_goes_up_down_and_up_again(database_url: str, engine: Engine) -> None:
    config = alembic_config(database_url)
    revisions = [s.revision for s in ScriptDirectory.from_config(config).walk_revisions()][::-1]

    for revision in revisions:
        command.upgrade(config, revision)
        after_first = _schema(engine)
        command.downgrade(config, "-1")
        command.upgrade(config, revision)
        assert _schema(engine) == after_first, revision

    command.downgrade(config, "base")
    assert _tables(engine) == set()


def test_migrations_match_the_models(database_url: str, engine: Engine) -> None:
    command.upgrade(alembic_config(database_url), "head")
    command.check(alembic_config(database_url))

    with temporary_database() as models_url:
        models_engine = create_engine(models_url)
        with models_engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION vector"))
        Base.metadata.create_all(models_engine)
        expected = _schema(models_engine)
        models_engine.dispose()

    actual = _schema(engine)
    for kind in _SCHEMA_QUERIES.keys() - _ONLY_IN_MIGRATIONS:
        assert actual[kind] == expected[kind], kind


def test_every_table_is_tenant_scoped(database_url: str, engine: Engine) -> None:
    """Reads the migrated database, so a new table cannot skip the rule by accident."""
    command.upgrade(alembic_config(database_url), "head")
    schema = _schema(engine)

    required = {
        table
        for table, column, *_, nullable, _default in schema["columns"]
        if column == "organization_id" and nullable == "NO"
    }
    assert _tables(engine) - required == NOT_TENANT_SCOPED


def test_links_between_tenant_tables_include_the_organization(
    database_url: str, engine: Engine
) -> None:
    command.upgrade(alembic_config(database_url), "head")

    for table, name, definition in _schema(engine)["constraints"]:
        definition = str(definition)
        if not definition.startswith("FOREIGN KEY"):
            continue
        target = definition.split("REFERENCES ")[1].split("(")[0]
        if target not in NOT_TENANT_SCOPED:
            assert definition.startswith("FOREIGN KEY (organization_id, "), (table, name)


def test_setup_data_migration_keeps_existing_rows(database_url: str, engine: Engine) -> None:
    """0007 makes the asset type required. Assets from before get one in their organization."""
    config = alembic_config(database_url)
    command.upgrade(config, "0006")
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO organizations (id, name, status)
                SELECT gen_random_uuid(), name, 'active' FROM unnest(ARRAY['A','B','C']) AS name;
                INSERT INTO customer_accounts
                    (id, organization_id, account_ref, name, status, version)
                SELECT gen_random_uuid(), id, 'ACC', 'Acme', 'active', 1 FROM organizations;
                INSERT INTO users (id, email, display_name, status)
                VALUES (gen_random_uuid(), 'c@example.test', 'C', 'active');
                INSERT INTO customer_account_members
                    (id, organization_id, customer_account_id, user_id, status)
                SELECT gen_random_uuid(), c.organization_id, c.id, u.id, 'active'
                FROM customer_accounts c, users u;
                INSERT INTO assets
                    (id, organization_id, customer_account_id, external_ref, status, version)
                SELECT gen_random_uuid(), c.organization_id, c.id, 'REF-' || n, 'active', 1
                FROM customer_accounts c JOIN organizations o ON o.id = c.organization_id,
                     generate_series(1, 2) AS n
                WHERE o.name <> 'C';
                """
            )
        )

    command.upgrade(config, "0007")

    with engine.connect() as connection:
        types = connection.execute(
            text(
                "SELECT o.name, t.code, count(*) FROM assets a"
                " JOIN asset_types t ON t.id = a.asset_type_id"
                " AND t.organization_id = a.organization_id"
                " JOIN organizations o ON o.id = a.organization_id"
                " GROUP BY o.name, t.code ORDER BY o.name"
            )
        ).all()
        versions = set(connection.scalars(text("SELECT version FROM customer_account_members")))
        type_count = connection.scalar(text("SELECT count(*) FROM asset_types"))
    assert [tuple(row) for row in types] == [("A", "UNSPECIFIED", 2), ("B", "UNSPECIFIED", 2)]
    assert (versions, type_count) == ({1}, 2)

    command.downgrade(config, "0006")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM assets")) == 4


def test_intake_migration_keeps_existing_rows(database_url: str, engine: Engine) -> None:
    """0008 gives old complaints a priority, and new numbers continue after the old ones."""
    config = alembic_config(database_url)
    command.upgrade(config, "0007")
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO organizations (id, name, status, settings)
                SELECT gen_random_uuid(), name, 'active', '{}' FROM unnest(ARRAY['A', 'B']) AS name;
                INSERT INTO customer_accounts
                    (id, organization_id, account_ref, name, status, version)
                SELECT gen_random_uuid(), id, 'ACC', 'Acme', 'active', 1 FROM organizations;
                INSERT INTO users (id, email, display_name, status)
                VALUES (gen_random_uuid(), 'c@example.test', 'C', 'active');
                INSERT INTO complaints (id, organization_id, reference, customer_account_id,
                    created_by_user_id, description, status, version)
                SELECT gen_random_uuid(), c.organization_id, r.reference, c.id, u.id, 'Broken',
                       r.status, 1
                FROM customer_accounts c JOIN organizations o ON o.id = c.organization_id, users u,
                     (VALUES ('FO-2', 'completed'), ('FO-10', 'cancelled'), ('OLD-99', 'approved'))
                       AS r (reference, status)
                WHERE o.name = 'A';
                """
            )
        )

    command.upgrade(config, "0008")

    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT DISTINCT priority, severity, reopen_count FROM complaints")
        ).all()
        counters = connection.execute(
            text("SELECT prefix, last_number FROM reference_counters")
        ).all()
    assert [tuple(row) for row in rows] == [("normal", None, 0)]
    assert [tuple(row) for row in counters] == [("FO", 10)]

    command.downgrade(config, "0007")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM complaints")) == 3


def test_work_migration_keeps_existing_assignment_reviews(
    database_url: str, engine: Engine
) -> None:
    """Before 0009 an assignment review had to name a technician, but not the work order."""
    config = alembic_config(database_url)
    command.upgrade(config, "0008")
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO organizations (id, name, status, settings)
                VALUES (gen_random_uuid(), 'A', 'active', '{}');
                INSERT INTO customer_accounts
                    (id, organization_id, account_ref, name, status, version)
                SELECT gen_random_uuid(), id, 'ACC', 'Acme', 'active', 1 FROM organizations;
                INSERT INTO users (id, email, display_name, status)
                VALUES (gen_random_uuid(), 't@example.test', 'T', 'active');
                INSERT INTO technician_profiles (id, organization_id, user_id, status, version)
                SELECT gen_random_uuid(), o.id, u.id, 'active', 1 FROM organizations o, users u;
                INSERT INTO complaints (id, organization_id, reference, customer_account_id,
                    created_by_user_id, description, status, priority, reopen_count, symptoms,
                    version)
                SELECT gen_random_uuid(), c.organization_id, 'FO-1', c.id, u.id, 'Broken',
                       'pending_assignment_approval', 'normal', 0, '{}', 1
                FROM customer_accounts c, users u;
                INSERT INTO work_orders
                    (id, organization_id, complaint_id, reference, status, version)
                SELECT gen_random_uuid(), organization_id, id, 'WO-1', 'created', 1 FROM complaints;
                INSERT INTO technician_assignments (id, organization_id, work_order_id,
                    technician_profile_id, status, proposed_by_type, version)
                SELECT gen_random_uuid(), w.organization_id, w.id, t.id, 'proposed', 'workflow', 1
                FROM work_orders w, technician_profiles t;
                INSERT INTO approval_requests (id, organization_id, approval_type, complaint_id,
                    technician_assignment_id, version, status, requested_by_type)
                SELECT gen_random_uuid(), w.organization_id, 'assignment_review', w.complaint_id,
                       a.id, 1, 'pending', 'workflow'
                FROM work_orders w, technician_assignments a;
                """
            )
        )

    command.upgrade(config, "0009")

    with engine.begin() as connection:
        linked = connection.scalar(
            text("SELECT r.work_order_id = w.id FROM approval_requests r, work_orders w")
        )
        assert linked is True
        # What was refused before: a review when nobody is eligible.
        connection.execute(text("UPDATE approval_requests SET technician_assignment_id = NULL"))

    command.downgrade(config, "0008")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM approval_requests")) == 1
    # The later ones work on these rows too.
    command.upgrade(config, "head")
    command.downgrade(config, "0009")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM complaints")) == 1
    command.upgrade(config, "head")


def test_files_migration_keeps_existing_rows(database_url: str, engine: Engine) -> None:
    """0014 gives files from before a name and a side. Links are not checked here."""
    config = alembic_config(database_url)
    command.upgrade(config, "0013")
    with engine.begin() as connection:
        connection.execute(text("SET session_replication_role = replica"))
        connection.execute(
            text(
                """
                INSERT INTO evidence_items (id, organization_id, complaint_id, work_order_id,
                    submitted_by_user_id, evidence_type, storage_key, content_type, size_bytes,
                    checksum_sha256, status)
                SELECT gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), job,
                       gen_random_uuid(), 'photo', 'evidence/' || n, 'image/jpeg', 10,
                       repeat('0', 64), 'available'
                FROM (VALUES (1, NULL::uuid), (2, gen_random_uuid())) AS rows(n, job)
                """
            )
        )

    command.upgrade(config, "0014")

    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT original_file_name, submitted_role, used_for FROM evidence_items"
                " ORDER BY storage_key"
            )
        ).all()
    assert [tuple(row) for row in rows] == [
        ("file", "customer", None),
        ("file", "technician", None),
    ]
    command.downgrade(config, "0013")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM evidence_items")) == 2


def test_conversations_migration_keeps_existing_rows(database_url: str, engine: Engine) -> None:
    """0015 allows one chat for each role. Going back closes all but the last used one."""
    config = alembic_config(database_url)
    command.upgrade(config, "0014")
    insert = """
        INSERT INTO conversations (id, organization_id, scope, role_context, created_by_user_id,
            channel, status, {link}, updated_at {more})
        SELECT gen_random_uuid(), md5('org')::uuid, scope, role, md5('person')::uuid, 'web',
               'active', md5('item')::uuid, now() - hours * interval '1 hour' {value}
        FROM (VALUES {rows}) AS rows(scope, role, hours)
    """
    with engine.begin() as connection:
        connection.execute(text("SET session_replication_role = replica"))
        for link, values in (
            ("linked_complaint_id", "('complaint', 'customer', 2)"),
            ("linked_work_order_id", "('work_order', 'technician', 2)"),
        ):
            connection.execute(text(insert.format(link=link, rows=values, more="", value="")))

    command.upgrade(config, "0015")

    with engine.begin() as connection:
        connection.execute(text("SET session_replication_role = replica"))
        kept = connection.execute(
            text(
                "SELECT count(*), count(DISTINCT agent_thread_id), min(version), max(version),"
                " bool_and(last_activity_at = updated_at) FROM conversations"
            )
        ).one()
        assert tuple(kept) == (2, 2, 1, 1, True)
        connection.execute(
            text(
                insert.format(
                    link="linked_complaint_id",
                    rows="('complaint', 'admin', 1)",
                    more=", version, last_activity_at",
                    value=", 1, now() - hours * interval '1 hour'",
                )
            )
        )

    command.downgrade(config, "0014")

    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT role_context, status FROM conversations ORDER BY role_context")
        ).all()
    assert [tuple(row) for row in rows] == [
        ("admin", "active"),
        ("customer", "closed"),
        ("technician", "active"),
    ]
    command.upgrade(config, "head")


def test_going_back_deletes_only_the_cards_of_new_problems(
    database_url: str, engine: Engine
) -> None:
    """0020: the complaints that were reported in a chat stay. Links are not checked here."""
    config = alembic_config(database_url)
    command.upgrade(config, "0020")
    with engine.begin() as connection:
        connection.execute(text("SET session_replication_role = replica"))
        connection.execute(
            text(
                """
                INSERT INTO prepared_actions (id, organization_id, conversation_id, run_id, kind,
                    complaint_id, asset_id, content, status, result, expires_at, closed_at)
                SELECT md5(kind || status)::uuid, md5('org')::uuid, gen_random_uuid(),
                       gen_random_uuid(), kind, complaint, asset, '{}', status, result, now(),
                       CASE WHEN status = 'done' THEN now() END
                FROM (VALUES
                    ('create_complaint', 'open', NULL, NULL::uuid, gen_random_uuid()),
                    ('create_complaint', 'done', 'created', gen_random_uuid(), NULL),
                    ('cancel_complaint', 'open', NULL, gen_random_uuid(), NULL)
                ) AS rows(kind, status, result, complaint, asset);
                INSERT INTO messages (id, organization_id, conversation_id, sequence, message_type,
                    content, card_type, prepared_action_id)
                SELECT gen_random_uuid(), organization_id, conversation_id, 1, 'card', 'A card',
                       'confirmation', id
                FROM prepared_actions;
                """
            )
        )

    command.downgrade(config, "0019")

    with engine.connect() as connection:
        kept = connection.execute(
            text(
                "SELECT a.kind FROM messages m JOIN prepared_actions a"
                " ON a.id = m.prepared_action_id"
            )
        ).all()
        cards = connection.scalar(text("SELECT count(*) FROM messages"))
    assert ([tuple(row) for row in kept], cards) == ([("cancel_complaint",)], 1)
    command.upgrade(config, "head")


def test_going_back_deletes_only_the_cards_of_assignments_releases_and_changes(
    database_url: str, engine: Engine
) -> None:
    """0026: the cards of Part B stay. Links are not checked here."""
    config = alembic_config(database_url)
    command.upgrade(config, "0026")
    with engine.begin() as connection:
        connection.execute(text("SET session_replication_role = replica"))
        connection.execute(
            text(
                """
                INSERT INTO prepared_actions (id, organization_id, conversation_id, run_id, kind,
                    complaint_id, approval_request_id, technician_profile_id, assignment_id,
                    asset_id, content, status, error_code, error_details, expires_at, closed_at)
                SELECT gen_random_uuid(), md5('org')::uuid, gen_random_uuid(), gen_random_uuid(),
                       kind, gen_random_uuid(), review, technician, assignment, asset,
                       content::jsonb, status, error, details::jsonb, now(),
                       CASE WHEN status <> 'open' THEN now() END
                FROM (VALUES
                    ('decide_review', gen_random_uuid(), NULL::uuid, NULL::uuid, NULL::uuid,
                     '{"review": "report_review"}', 'open', NULL, NULL),
                    ('decide_review', gen_random_uuid(), gen_random_uuid(), NULL, NULL,
                     '{"review": "assignment_review"}', 'failed', 'TECHNICIAN_NOT_ELIGIBLE',
                     '{"reasons": ["on_time_off"]}'),
                    ('release_assignment', NULL, NULL, gen_random_uuid(), NULL, '{}', 'open',
                     NULL, NULL),
                    ('change_complaint', NULL, NULL, NULL, gen_random_uuid(), '{}', 'open',
                     NULL, NULL),
                    ('cancel_complaint', NULL, NULL, NULL, NULL, '{}', 'open', NULL, NULL)
                ) AS rows(kind, review, technician, assignment, asset, content, status, error,
                          details);
                INSERT INTO messages (id, organization_id, conversation_id, sequence, message_type,
                    content, card_type, prepared_action_id)
                SELECT gen_random_uuid(), organization_id, conversation_id, 1, 'card', 'A card',
                       'confirmation', id
                FROM prepared_actions;
                """
            )
        )

    command.downgrade(config, "0025")

    with engine.connect() as connection:
        kept = connection.scalars(
            text(
                "SELECT a.kind FROM messages m JOIN prepared_actions a"
                " ON a.id = m.prepared_action_id ORDER BY a.kind"
            )
        ).all()
        cards = connection.scalar(text("SELECT count(*) FROM messages"))
    assert (list(kept), cards) == (["cancel_complaint", "decide_review"], 2)
    command.upgrade(config, "head")


def test_existing_assignment_reviews_get_their_attempt(database_url: str, engine: Engine) -> None:
    """0022: rejections count since the last approved review; no old review becomes manual."""
    config = alembic_config(database_url)
    command.upgrade(config, "0021")
    with engine.begin() as connection:
        # Links are not checked here; only the order of the reviews matters.
        connection.execute(text("SET session_replication_role = replica"))
        connection.execute(
            text(
                """
                INSERT INTO approval_requests (id, organization_id, approval_type, kind,
                    complaint_id, work_order_id, version, status, requested_by_type, created_at)
                SELECT md5(v::text)::uuid, md5('org')::uuid, type, kind, md5('complaint')::uuid,
                       CASE WHEN type = 'assignment_review' THEN md5('order')::uuid END,
                       v, status, 'workflow', now() + v * interval '1 minute'
                FROM (VALUES
                    (1, 'assignment_review', NULL, 'rejected'),
                    (2, 'assignment_review', NULL, 'rejected'),
                    (3, 'assignment_review', NULL, 'approved'),
                    (4, 'assignment_review', NULL, 'rejected'),
                    (5, 'assignment_review', NULL, 'pending'),
                    (6, 'complaint_review', 'initial', 'approved')
                ) AS rows(v, type, kind, status);
                """
            )
        )

    command.upgrade(config, "0022")

    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT version, attempt, manual_selection FROM approval_requests ORDER BY 1")
        ).all()
    assert [tuple(row) for row in rows] == [
        (1, 1, False),
        (2, 2, False),
        (3, 3, False),
        (4, 1, False),
        (5, 2, False),
        (6, None, False),
    ]
    command.downgrade(config, "0021")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM approval_requests")) == 6
    command.upgrade(config, "head")


def test_going_back_keeps_the_parts_as_notes(database_url: str, engine: Engine) -> None:
    """0027: no text of a technician is lost. Links are not checked here."""
    config = alembic_config(database_url)
    command.upgrade(config, "0027")
    with engine.begin() as connection:
        connection.execute(text("SET session_replication_role = replica"))
        connection.execute(
            text(
                """
                INSERT INTO work_order_updates (id, organization_id, work_order_id, author_user_id,
                    update_type, description)
                SELECT gen_random_uuid(), md5('parts')::uuid, gen_random_uuid(),
                       gen_random_uuid(), type, type
                FROM (VALUES ('part_used'), ('observation')) AS rows(type)
                """
            )
        )

    command.downgrade(config, "0026")

    with engine.connect() as connection:
        kept = connection.execute(
            text(
                "SELECT description, update_type FROM work_order_updates"
                " WHERE organization_id = md5('parts')::uuid ORDER BY description"
            )
        ).all()
    assert [tuple(row) for row in kept] == [("observation", "observation"), ("part_used", "note")]
    command.upgrade(config, "head")


def test_going_back_deletes_only_the_cards_of_technicians(
    database_url: str, engine: Engine
) -> None:
    """0028: the answer of a customer stays, and also the blocker that a card has reported. Links
    are not checked here."""
    config = alembic_config(database_url)
    command.upgrade(config, "0028")
    with engine.begin() as connection:
        connection.execute(text("SET session_replication_role = replica"))
        connection.execute(
            text(
                """
                INSERT INTO prepared_actions (id, organization_id, conversation_id, run_id, kind,
                    complaint_id, information_request_id, work_order_id, content, status, result,
                    expires_at, closed_at)
                SELECT gen_random_uuid(), md5('cards')::uuid, gen_random_uuid(),
                       gen_random_uuid(), kind, gen_random_uuid(), question, job, '{}', status,
                       result, now(), CASE WHEN status <> 'open' THEN now() END
                FROM (VALUES
                    ('report_blocker', NULL::uuid, gen_random_uuid(), 'done', 'blocker_reported'),
                    ('add_files', NULL, gen_random_uuid(), 'done', 'files_added'),
                    ('submit_completion', NULL, gen_random_uuid(), 'done', 'report_sent'),
                    ('answer_question', gen_random_uuid(), gen_random_uuid(), 'open', NULL),
                    ('answer_question', gen_random_uuid(), NULL, 'done', 'answered'),
                    ('cancel_complaint', NULL, NULL, 'open', NULL)
                ) AS rows(kind, question, job, status, result);
                INSERT INTO messages (id, organization_id, conversation_id, sequence, message_type,
                    content, card_type, prepared_action_id)
                SELECT gen_random_uuid(), organization_id, conversation_id, 1, 'card', 'A card',
                       'confirmation', id
                FROM prepared_actions WHERE organization_id = md5('cards')::uuid;
                INSERT INTO work_order_blockers (id, organization_id, work_order_id, reason,
                    description, reported_by_user_id)
                VALUES (gen_random_uuid(), md5('cards')::uuid, gen_random_uuid(), 'other', 'No key',
                    gen_random_uuid());
                """
            )
        )
        wrong = text(
            "INSERT INTO prepared_actions (id, organization_id, conversation_id, run_id, kind,"
            " complaint_id, work_order_id, content, status, expires_at)"
            " VALUES (gen_random_uuid(), md5('cards')::uuid, gen_random_uuid(), gen_random_uuid(),"
            " :kind, gen_random_uuid(), CASE WHEN :has_job THEN gen_random_uuid() END, '{}',"
            " 'open', now())"
        )
        for kind, has_job in (("report_blocker", False), ("cancel_complaint", True)):
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.execute(wrong, {"kind": kind, "has_job": has_job})

    command.downgrade(config, "0027")

    with engine.connect() as connection:
        kept = connection.scalars(
            text(
                "SELECT a.kind FROM messages m JOIN prepared_actions a"
                " ON a.id = m.prepared_action_id"
                " WHERE m.organization_id = md5('cards')::uuid ORDER BY a.kind"
            )
        ).all()
        cards = connection.scalar(
            text("SELECT count(*) FROM messages WHERE organization_id = md5('cards')::uuid")
        )
        blockers = connection.scalar(
            text(
                "SELECT count(*) FROM work_order_blockers"
                " WHERE organization_id = md5('cards')::uuid"
            )
        )
    assert (list(kept), cards, blockers) == (["answer_question", "cancel_complaint"], 2, 1)
    command.upgrade(config, "head")


def test_going_back_leaves_documents_that_can_be_checked(database_url: str, engine: Engine) -> None:
    """0030: before it, nothing could be published."""
    config = alembic_config(database_url)
    command.upgrade(config, "0029")
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO organizations (id, name, status)
                VALUES (md5('docs')::uuid, 'Docs', 'active');
                INSERT INTO users (id, email, display_name, status)
                VALUES (md5('admin')::uuid, 'docs@example.test', 'Admin', 'active');
                INSERT INTO knowledge_documents (id, organization_id, title, doc_type, audience,
                    language)
                VALUES (md5('doc')::uuid, md5('docs')::uuid, 'Pump', 'manual', 'technical', 'en');
                INSERT INTO knowledge_doc_versions (id, organization_id, document_id, number,
                    status, file_name, storage_key, checksum_sha256, size_bytes, page_count,
                    uploaded_by_user_id, checked_at)
                SELECT md5('v' || n)::uuid, md5('docs')::uuid, md5('doc')::uuid, n, 'checked',
                       'a.pdf', 'k', 'sum' || n, 1, 1, md5('admin')::uuid, now()
                FROM generate_series(1, 4) AS n;
                INSERT INTO ingestion_jobs (id, organization_id, document_version_id, status,
                    stage, attempts, ended_at)
                VALUES (gen_random_uuid(), md5('docs')::uuid, md5('v1')::uuid, 'succeeded',
                    'reading', 1, now());
                """
            )
        )
    command.upgrade(config, "0030")
    with engine.begin() as connection:
        assert connection.execute(
            text("SELECT d.version, j.kind FROM knowledge_documents d, ingestion_jobs j")
        ).all() == [(1, "check")]
        connection.execute(
            text(
                """
                INSERT INTO ingestion_jobs (id, organization_id, document_version_id, kind, status,
                    stage, attempts, ended_at)
                VALUES (md5('job')::uuid, md5('docs')::uuid, md5('v1')::uuid, 'prepare',
                    'succeeded', 'embedding', 1, now());
                INSERT INTO knowledge_chunks (id, organization_id, document_version_id,
                    ingestion_job_id, position, text, context, section, page_start, page_end, kind,
                    content_hash, embedding_model)
                VALUES (gen_random_uuid(), md5('docs')::uuid, md5('v1')::uuid, md5('job')::uuid, 0,
                    'x', '', '', 1, 1, 'text', 'h', 'fake');
                UPDATE knowledge_doc_versions SET status = 'published', published_at = now(),
                    index_job_id = md5('job')::uuid WHERE number = 1;
                UPDATE knowledge_doc_versions SET status = 'superseded', superseded_at = now()
                    WHERE number = 2;
                UPDATE knowledge_doc_versions SET status = 'revoked', revoked_at = now()
                    WHERE number IN (3, 4);
                UPDATE knowledge_doc_versions SET file_deleted_at = now() WHERE number = 4;
                """
            )
        )
        for wrong in (
            # Two versions of one document can never be found.
            "UPDATE knowledge_doc_versions SET status = 'published', published_at = now(),"
            " superseded_at = NULL, index_job_id = md5('job')::uuid WHERE number = 2",
            "UPDATE knowledge_doc_versions SET index_job_id = NULL WHERE number = 1",
        ):
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.execute(text(wrong))

    command.downgrade(config, "0029")

    with engine.connect() as connection:
        versions = connection.execute(
            text("SELECT status, refusal FROM knowledge_doc_versions ORDER BY number")
        ).all()
        jobs = connection.scalar(text("SELECT count(*) FROM ingestion_jobs"))
    assert versions == [("checked", None)] * 3 + [("rejected", "file_missing")]
    assert jobs == 1
    command.upgrade(config, "head")


def test_going_back_leaves_no_answer_with_a_gap(database_url: str, engine: Engine) -> None:
    """0031: the older app does not know the event `sources`, and a stream counts its events."""
    config = alembic_config(database_url)
    command.upgrade(config, "0031")
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                -- Without the conversations and messages of these runs.
                SET LOCAL session_replication_role = replica;
                INSERT INTO agent_runs (id, organization_id, conversation_id, user_message_id,
                    answer_message_id, created_by_user_id, responder, status, finished_at,
                    event_count, model_calls, input_tokens, output_tokens)
                SELECT md5(name)::uuid, gen_random_uuid(), gen_random_uuid(), gen_random_uuid(),
                       gen_random_uuid(), gen_random_uuid(), 'agent', 'completed', now(), 2, 0, 0, 0
                FROM unnest(ARRAY['with', 'without']) AS name;
                INSERT INTO agent_run_events (id, organization_id, run_id, sequence, event_type,
                    payload)
                VALUES (gen_random_uuid(), gen_random_uuid(), md5('with')::uuid, 1, 'text_delta',
                        '{}'),
                       (gen_random_uuid(), gen_random_uuid(), md5('with')::uuid, 2, 'sources',
                        '{}'),
                       (gen_random_uuid(), gen_random_uuid(), md5('without')::uuid, 1,
                        'text_delta', '{}');
                """
            )
        )
    command.downgrade(config, "0030")
    with engine.connect() as connection:
        left = connection.execute(text("SELECT run_id, event_type FROM agent_run_events")).all()
        expired = connection.scalars(
            text("SELECT id FROM agent_runs WHERE events_deleted_at IS NOT NULL")
        ).all()
        ids = connection.execute(text("SELECT md5('with')::uuid, md5('without')::uuid")).one()
    assert left == [(ids[1], "text_delta")]
    assert expired == [ids[0]]
    command.upgrade(config, "head")


def test_the_scan_of_files_can_be_taken_back(database_url: str, engine: Engine) -> None:
    config = alembic_config(database_url)
    command.upgrade(config, "0031")
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                -- Without the complaints and people of these files.
                SET LOCAL session_replication_role = replica;
                INSERT INTO evidence_items (id, organization_id, complaint_id,
                    submitted_by_user_id, evidence_type, storage_key, content_type, size_bytes,
                    checksum_sha256, status, original_file_name, submitted_role)
                SELECT gen_random_uuid(), gen_random_uuid(), gen_random_uuid(),
                       gen_random_uuid(), kind, name, 'x', 1, repeat('0', 64), status, name,
                       'customer'
                FROM (VALUES ('photo', 'photo', 'available'), ('old', 'document', 'available'),
                             ('unfinished', 'document', 'pending')) AS files (name, kind, status);
                """
            )
        )

    def states() -> dict[str, str]:
        with engine.connect() as connection:
            rows = connection.execute(text("SELECT storage_key, status FROM evidence_items"))
            return {row.storage_key: row.status for row in rows}

    before = states()
    command.upgrade(config, "0032")
    # Nobody has ever scanned the old one.
    assert states() == {"photo": "available", "old": "checking", "unfinished": "pending"}
    command.downgrade(config, "0031")
    assert states() == before

    command.upgrade(config, "0032")
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE evidence_items SET status = 'refused', refusal = 'virus'"
                " WHERE storage_key = 'old'"
            )
        )
    command.downgrade(config, "0031")
    # The cleanup of the older app deletes it.
    assert states()["old"] == "rejected"
