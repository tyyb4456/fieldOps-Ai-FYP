"""Migrations with much data (Doc 12 Phase 12, task 14; ADR 0016).

    uv run python -m devtools.much_data --complaints 200000 --back-to 0037

It makes a database of its own on the PostgreSQL of this computer, fills it, takes it back to an
older version, and then runs each migration: how long it takes, and which tables it locks. The
database is deleted at the end. The development database is never touched.

200,000 complaints are about three years of a large company. They need 6 GB, and a few minutes. The
text is made up. ``test_migration_rules`` uses the same data, but less of it.

The rules for a new migration are in Doc 03 §13. ``broken_rules`` checks them.
"""

import argparse
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import Connection, create_engine, event, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.pool import NullPool

from app.config import BACKEND, Settings
from app.infrastructure.checkpointing.factory import setup_checkpointer

# From this many rows on, a table of the filled database counts as big.
BIG = 1000

# These stay small, or belong to a few organizations. A test finds a table that is neither here nor
# filled.
SMALL = frozenset(
    {
        "agent_run_events",  # Deleted after a day.
        "asset_type_skills",
        "asset_types",
        "assets",
        "audit_reasons",
        "background_signs",
        "complaint_notes",
        "customer_account_members",
        "erasures",
        "import_jobs",
        "import_rows",  # Deleted after 30 days.
        "information_requests",
        "information_responses",
        "investigation_reports",
        "knowledge_document_models",
        "prepared_actions",
        "reference_counters",
        "restores",
        "retention_days",
        "retention_switch",
        "service_regions",
        "skill_catalog",
        "task_failures",
        "technician_recommendations",
        "technician_regions",
        "technician_skills",
        "technician_time_off",
        "technician_work_hours",
        "user_invitations",
        "work_order_blockers",
        "work_order_required_skills",
    }
)

# Each row has an ID that follows from its number, so the statements need not know each other, and
# four of them can run at the same time.
_FUNCTIONS = """
CREATE FUNCTION pg_temp.u(k text, i bigint) RETURNS uuid LANGUAGE sql IMMUTABLE
    AS $$ SELECT md5(k || i::text)::uuid $$;
CREATE FUNCTION pg_temp.words(i bigint, n int) RETURNS text LANGUAGE sql
    AS $$ SELECT string_agg(md5((i * 31 + g)::text), ' ') FROM generate_series(1, n) g $$;
CREATE FUNCTION pg_temp.vec(s bigint) RETURNS vector LANGUAGE sql VOLATILE
    AS $$ SELECT array_agg((random() - 0.5)::real + 0 * s)::vector(384)
          FROM generate_series(1, 384) $$;
CREATE FUNCTION pg_temp.day(i bigint) RETURNS timestamptz LANGUAGE sql STABLE
    AS $$ SELECT now() - (i % 1090) * interval '1 day' $$;
"""

# ``:n`` complaints, ``:d`` documents.
_ROWS: dict[str, str] = {
    "organizations": """(id, name, status, created_at)
        SELECT pg_temp.u('o', i), 'Org ' || i, 'active', now() - interval '10 years'
        FROM generate_series(0, 3) i""",
    "users": """(id, email, display_name, status)
        SELECT pg_temp.u('usr', i), 'u' || i || '@example.com', 'Person ' || i, 'active'
        FROM generate_series(0, 4199) i""",
    "organization_members": """(id, organization_id, user_id, role, status, version)
        SELECT pg_temp.u('m', i), pg_temp.u('o', i % 4), pg_temp.u('usr', i),
            CASE WHEN i < 100 THEN 'admin' ELSE 'technician' END, 'active', 1
        FROM generate_series(0, 199) i""",
    "technician_profiles": """(id, organization_id, user_id, status, version)
        SELECT pg_temp.u('t', i), pg_temp.u('o', i % 4), pg_temp.u('usr', i), 'active', 1
        FROM generate_series(100, 199) i""",
    "customer_accounts": """(id, organization_id, account_ref, name, status, version)
        SELECT pg_temp.u('ca', i), pg_temp.u('o', i % 4), 'C' || i, 'Customer ' || i, 'active', 1
        FROM generate_series(0, 3999) i""",
    "conversations": """(id, organization_id, scope, role_context, created_by_user_id, channel,
            status, version, linked_complaint_id, purpose, created_at, last_activity_at)
        SELECT pg_temp.u('conv', i), pg_temp.u('o', i % 4), 'complaint', 'customer',
            pg_temp.u('usr', 200 + i % 4000), 'web', 'closed', 1, pg_temp.u('c', i), 'intake',
            pg_temp.day(i), pg_temp.day(i)
        FROM generate_series(0, :n / 2 - 1) i""",
    "complaints": """(id, organization_id, reference, customer_account_id, created_by_user_id,
            conversation_id, description, symptoms, status, version, priority, reopen_count,
            created_at, updated_at, completed_at, closed_by, status_changed_at)
        SELECT pg_temp.u('c', i), pg_temp.u('o', i % 4), 'CMP-' || i, pg_temp.u('ca', i % 4000),
            pg_temp.u('usr', 200 + i % 4000), CASE WHEN i < :n / 2 THEN pg_temp.u('conv', i) END,
            pg_temp.words(i, 8), '{}',
            CASE WHEN i % 50 = 0 THEN 'pending_admin_review' ELSE 'completed' END, 5, 'normal', 0,
            pg_temp.day(i), pg_temp.day(i), CASE WHEN i % 50 <> 0 THEN pg_temp.day(i) END,
            CASE WHEN i % 50 <> 0 THEN 'customer' END, pg_temp.day(i)
        FROM generate_series(0, :n - 1) i""",
    "complaint_status_history": """(id, organization_id, complaint_id, previous_status, new_status,
            actor_type, created_at)
        SELECT gen_random_uuid(), pg_temp.u('o', i % 4), pg_temp.u('c', i), 'approved',
            'completed', 'system', pg_temp.day(i) + g * interval '1 hour'
        FROM generate_series(0, :n - 1) i, generate_series(1, 7) g""",
    "work_orders": """(id, organization_id, complaint_id, reference, status, version, created_at)
        SELECT pg_temp.u('w', i), pg_temp.u('o', i % 4), pg_temp.u('c', i), 'WO-' || i,
            'completed', 3, pg_temp.day(i)
        FROM generate_series(0, :n - 1) i""",
    "workflow_runs": """(id, organization_id, complaint_id, run_number, run_kind, graph_version,
            execution_status, finished_at, created_at, updated_at, checkpoints_deleted_at)
        SELECT pg_temp.u('r', i), pg_temp.u('o', i % 4), pg_temp.u('c', i), 1, 'initial',
            'lifecycle-3', CASE WHEN i % 50 = 0 THEN 'waiting_for_human' ELSE 'completed' END,
            CASE WHEN i % 50 <> 0 THEN pg_temp.day(i) END, pg_temp.day(i), pg_temp.day(i),
            CASE WHEN i % 50 <> 0 AND i % 1090 > 30 THEN now() END
        FROM generate_series(0, :n - 1) i""",
    "workflow_leases": """(id, organization_id, fencing_token, heartbeat_at)
        SELECT pg_temp.u('r', i), pg_temp.u('o', i % 4), 3, now()
        FROM generate_series(0, :n - 1) i""",
    "technician_assignments": """(id, organization_id, work_order_id, technician_profile_id,
            status, proposed_by_type, version)
        SELECT pg_temp.u('ta', i), pg_temp.u('o', i % 4), pg_temp.u('w', i),
            pg_temp.u('t', 100 + i % 100), 'completed', 'system', 2
        FROM generate_series(0, :n - 1) i""",
    "completion_submissions": """(id, organization_id, work_order_id, version,
            submitted_by_user_id, work_performed, observations, parts_used, evidence_item_ids,
            validation_result, missing_fields, outcome)
        SELECT pg_temp.u('cs', i), pg_temp.u('o', i % 4), pg_temp.u('w', i), 1,
            pg_temp.u('usr', 100 + i % 100), to_jsonb(pg_temp.words(i, 6)), '[]', '[]', '[]',
            'complete', '[]', 'fixed'
        FROM generate_series(0, :n - 1) i""",
    "approval_requests": """(id, organization_id, approval_type, kind, complaint_id, work_order_id,
            completion_submission_id, version, status, requested_by_type, attempt, created_at)
        SELECT pg_temp.u('a' || g, i), pg_temp.u('o', i % 4),
            (ARRAY['complaint_review', 'assignment_review', 'report_review'])[g],
            CASE WHEN g = 1 THEN 'initial' END, pg_temp.u('c', i),
            CASE WHEN g > 1 THEN pg_temp.u('w', i) END,
            CASE WHEN g = 3 THEN pg_temp.u('cs', i) END, 1, 'approved', 'workflow',
            CASE WHEN g = 2 THEN 1 END, pg_temp.day(i) + g * interval '1 hour'
        FROM generate_series(0, :n - 1) i, generate_series(1, 3) g""",
    "approval_decisions": """(id, organization_id, approval_request_id, outcome,
            decided_by_user_id)
        SELECT gen_random_uuid(), pg_temp.u('o', i % 4), pg_temp.u('a' || g, i), 'approved',
            pg_temp.u('usr', i % 100)
        FROM generate_series(0, :n - 1) i, generate_series(1, 3) g""",
    "completion_reports": """(id, organization_id, complaint_id, work_order_id,
            completion_submission_id, approval_request_id, generator, content, choices,
            evidence_item_ids)
        SELECT pg_temp.u('cr', i), pg_temp.u('o', i % 4), pg_temp.u('c', i), pg_temp.u('w', i),
            pg_temp.u('cs', i), pg_temp.u('a3', i), 'plain', to_jsonb(pg_temp.words(i, 20)), '{}',
            '[]'
        FROM generate_series(0, :n - 1) i""",
    "work_order_updates": """(id, organization_id, work_order_id, author_user_id, update_type,
            description)
        SELECT gen_random_uuid(), pg_temp.u('o', i % 4), pg_temp.u('w', i),
            pg_temp.u('usr', 100 + i % 100), 'note', pg_temp.words(i, 3)
        FROM generate_series(0, :n - 1) i, generate_series(1, 4) g""",
    "evidence_items": """(id, organization_id, complaint_id, work_order_id, submitted_by_user_id,
            evidence_type, storage_key, content_type, size_bytes, checksum_sha256, status,
            original_file_name, submitted_role, used_for, used_by_id, created_at)
        SELECT pg_temp.u('e' || g, i), pg_temp.u('o', i % 4), pg_temp.u('c', i),
            CASE WHEN g = 2 THEN pg_temp.u('w', i) END, pg_temp.u('usr', 100 + i % 100), 'photo',
            'evidence/' || pg_temp.u('o', i % 4) || '/' || pg_temp.u('e' || g, i) || '.jpg',
            'image/jpeg', 300000, md5(i::text) || md5(g::text), 'available', 'photo.jpg',
            CASE WHEN g = 1 THEN 'customer' ELSE 'technician' END, 'complaint', pg_temp.u('c', i),
            pg_temp.day(i)
        FROM generate_series(0, :n - 1) i, generate_series(1, 2) g""",
    "messages": """(id, organization_id, conversation_id, sequence, message_type, content,
            sender_user_id, run_id, outcome, created_at)
        SELECT pg_temp.u('msg' || g, i), pg_temp.u('o', i % 4), pg_temp.u('conv', i), g,
            CASE WHEN g % 2 = 1 THEN 'user' ELSE 'assistant' END, pg_temp.words(i * 10 + g, 8),
            CASE WHEN g % 2 = 1 THEN pg_temp.u('usr', 200 + i % 4000) END,
            CASE WHEN g % 2 = 0 THEN pg_temp.u('ar' || g, i) END,
            CASE WHEN g % 2 = 0 THEN 'completed' END, pg_temp.day(i)
        FROM generate_series(0, :n / 2 - 1) i, generate_series(1, 10) g""",
    "agent_runs": """(id, organization_id, conversation_id, user_message_id, answer_message_id,
            created_by_user_id, responder, status, event_count, finished_at, events_deleted_at,
            model_calls, input_tokens, output_tokens, created_at)
        SELECT pg_temp.u('ar' || g, i), pg_temp.u('o', i % 4), pg_temp.u('conv', i),
            pg_temp.u('msg' || (g - 1), i), pg_temp.u('msg' || g, i),
            pg_temp.u('usr', 200 + i % 4000), 'agent', 'completed', 5, now(), now(), 2, 1000, 100,
            pg_temp.day(i)
        FROM generate_series(0, :n / 2 - 1) i, unnest(ARRAY[2, 4, 6, 8, 10]) g""",
    "tool_executions": """(id, organization_id, run_id, tool_name, arguments, status, finished_at)
        SELECT gen_random_uuid(), pg_temp.u('o', i % 4), pg_temp.u('ar' || g, i),
            'get_complaint_details', '{}', 'succeeded', now()
        FROM generate_series(0, :n / 2 - 1) i, unnest(ARRAY[2, 4, 6, 8, 10]) g""",
    "outbox_events": """(id, organization_id, event_type, schema_version, aggregate_type,
            aggregate_id, payload, status, attempt_count, dispatched_at, created_at)
        SELECT pg_temp.u('ev' || g, i), pg_temp.u('o', i % 4), 'ComplaintApproved', 1, 'complaint',
            pg_temp.u('c', i),
            jsonb_build_object('complaint_id', pg_temp.u('c', i), 'run_number', 1), 'dispatched',
            1, pg_temp.day(i), pg_temp.day(i)
        FROM generate_series(0, :n - 1) i, generate_series(1, 8) g""",
    "event_receipts": """(id, organization_id, event_id, consumer)
        SELECT gen_random_uuid(), pg_temp.u('o', i % 4), pg_temp.u('ev' || g, i), 'workflow'
        FROM generate_series(0, :n - 1) i, generate_series(1, 7) g""",
    "audit_events": """(id, organization_id, actor_type, actor_id, source, action, resource_type,
            resource_id, outcome, changes, created_at)
        SELECT gen_random_uuid(), pg_temp.u('o', i % 4), 'user', pg_temp.u('usr', i % 100), 'api',
            'complaint.approved', 'complaint', pg_temp.u('c', i), 'succeeded',
            jsonb_build_object('from_status', 'approved', 'to_status', 'completed', 'complaint_id',
                pg_temp.u('c', i)), pg_temp.day(i)
        FROM generate_series(0, :n - 1) i, generate_series(1, 15) g""",
    "idempotency_records": """(id, organization_id, actor_type, actor_id, operation, key,
            request_fingerprint, status, completed_at, created_at)
        SELECT gen_random_uuid(), pg_temp.u('o', i % 4), 'user', pg_temp.u('usr', i % 4000),
            'complaint.create', gen_random_uuid()::text, md5(i::text), 'completed', now(),
            pg_temp.day(i)
        FROM generate_series(0, :n * 3 - 1) i""",
    "notifications": """(id, organization_id, recipient_user_id, role, type, source_id,
            complaint_id, created_at)
        SELECT pg_temp.u('n', i), pg_temp.u('o', i % 4), pg_temp.u('usr', i % 4000), 'customer',
            'work_finished', pg_temp.u('ns', i), pg_temp.u('c', i),
            now() - (i % 90) * interval '1 day'
        FROM generate_series(0, :n * 13 / 20 - 1) i""",
    "notification_emails": """(id, organization_id, notification_id, status, send_number, sent_at)
        SELECT pg_temp.u('ne', i), pg_temp.u('o', i % 4), pg_temp.u('n', i), 'sent', 0, now()
        FROM generate_series(0, :n / 5 - 1) i""",
    "knowledge_documents": """(id, organization_id, title, doc_type, audience, language, version)
        SELECT pg_temp.u('kd', i), pg_temp.u('o', i % 4), 'Manual ' || i, 'manual', 'technical',
            'en', 1
        FROM generate_series(0, :d - 1) i""",
    "knowledge_doc_versions": """(id, organization_id, document_id, number, status, file_name,
            storage_key, checksum_sha256, size_bytes, uploaded_by_user_id, page_count, checked_at,
            index_job_id, published_at)
        SELECT pg_temp.u('kv', i), pg_temp.u('o', i % 4), pg_temp.u('kd', i), 1, 'published',
            'm.pdf', 'knowledge/' || i || '.pdf', md5(i::text) || md5(i::text), 5000000,
            pg_temp.u('usr', 0), 200, now(), pg_temp.u('ij', i), now()
        FROM generate_series(0, :d - 1) i""",
    "ingestion_jobs": """(id, organization_id, document_version_id, status, stage, attempts, kind,
            ended_at)
        SELECT pg_temp.u('ij', i), pg_temp.u('o', i % 4), pg_temp.u('kv', i), 'succeeded',
            'embedding', 1, 'prepare', now()
        FROM generate_series(0, :d - 1) i""",
    "knowledge_pages": """(id, organization_id, document_version_id, number, text)
        SELECT gen_random_uuid(), pg_temp.u('o', i % 4), pg_temp.u('kv', i), g,
            pg_temp.words(i * 1000 + g, 60)
        FROM generate_series(0, :d - 1) i, generate_series(1, 200) g""",
    "knowledge_chunks": """(id, organization_id, document_version_id, ingestion_job_id, position,
            text, context, section, page_start, page_end, kind, content_hash, embedding_model,
            embedding)
        SELECT gen_random_uuid(), pg_temp.u('o', i % 4), pg_temp.u('kv', i), pg_temp.u('ij', i), g,
            pg_temp.words(i * 1000 + g, 45), 'c', 's', 1, 1, 'text', md5(g::text), 'm',
            pg_temp.vec(i * 1000 + g)
        FROM generate_series(0, :d - 1) i, generate_series(1, 250) g""",
    "langgraph.checkpoints": """(thread_id, checkpoint_ns, checkpoint_id, type, checkpoint,
            metadata)
        SELECT pg_temp.u('r', i)::text, '', g || '-' || i, 'msgpack',
            jsonb_build_object('v', 1, 'x', repeat(md5(g::text), 20)), '{}'
        FROM generate_series(0, :n - 1, 25) i, generate_series(1, 12) g""",
    "langgraph.checkpoint_blobs": """(thread_id, checkpoint_ns, channel, version, type, blob)
        SELECT pg_temp.u('r', i)::text, '', 'ch' || g, '1', 'msgpack',
            decode(repeat(md5(g::text), 4), 'hex')
        FROM generate_series(0, :n - 1, 25) i, generate_series(1, 20) g""",
    "langgraph.checkpoint_writes": """(thread_id, checkpoint_ns, checkpoint_id, task_id, idx,
            channel, type, blob)
        SELECT pg_temp.u('r', i)::text, '', g || '-' || i, 't', g, 'ch', 'msgpack',
            decode(repeat(md5(g::text), 4), 'hex')
        FROM generate_series(0, :n - 1, 25) i, generate_series(1, 30) g""",
}
FILLED = frozenset(name for name in _ROWS if "." not in name)
# These take the longest, so they start first.
_SLOW = ("audit_events", "messages", "outbox_events", "complaint_status_history", "event_receipts")


def _script(url: str) -> Config:
    config = Config(BACKEND / "alembic.ini")
    config.attributes["database_url"] = url
    return config


def fill(url: str, *, complaints: int) -> None:
    """The database has the newest version, and is empty."""
    engine = create_engine(url, poolclass=NullPool)
    numbers = {"n": complaints, "d": max(4, complaints * 3 // 2000)}

    def add(name: str) -> None:
        with engine.begin() as connection:
            # No foreign keys are checked, so the order does not matter. A test looks at them.
            connection.execute(text("SET LOCAL session_replication_role = replica"))
            connection.execute(text("SET LOCAL synchronous_commit = off"))
            connection.execute(text(_FUNCTIONS))
            connection.execute(text(f"INSERT INTO {name} {_ROWS[name]}"), numbers)

    names = sorted(_ROWS, key=lambda name: name not in _SLOW)
    with ThreadPoolExecutor(4) as together:
        list(together.map(add, names))
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("VACUUM ANALYZE"))
    engine.dispose()


# --- What a migration does ------------------------------------------------------------------


@dataclass
class _Schema:
    """The tables, and what belongs to them."""

    rows: dict[str, int]
    # A table that is written anew gets another file.
    files: dict[str, int]
    # By table and column: whether it can be empty, and whether it has a default.
    columns: dict[tuple[str, str], tuple[bool, bool]]
    indexes: dict[str, str]
    # Only those that were checked against every row.
    rules: dict[str, str]


_PUBLIC = "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'"


def _schema(url: str) -> _Schema:
    engine = create_engine(url, poolclass=NullPool)

    def ask(query: str) -> list[Any]:
        return list(connection.execute(text(query)))

    with engine.connect() as connection:
        found = _Schema(
            rows=dict(
                ask(f"SELECT relname, greatest(reltuples, 0)::bigint {_PUBLIC} WHERE relkind = 'r'")
            ),
            files=dict(ask(f"SELECT relname, relfilenode {_PUBLIC} WHERE relkind = 'r'")),
            columns={
                (table, column): (can_be_empty == "YES", default is not None)
                for table, column, can_be_empty, default in ask(
                    "SELECT table_name, column_name, is_nullable, column_default"
                    " FROM information_schema.columns WHERE table_schema = 'public'"
                )
            },
            indexes=dict(ask("SELECT indexname, tablename FROM pg_indexes")),
            rules=dict(
                ask(
                    "SELECT conname, conrelid::regclass::text FROM pg_constraint"
                    " WHERE convalidated AND contype IN ('c', 'f') AND conrelid <> 0"
                )
            ),
        )
    engine.dispose()
    return found


@dataclass
class Seen:
    """What one migration has done."""

    revision: str
    seconds: float = 0.0
    before: _Schema = field(repr=False, default_factory=lambda: _Schema({}, {}, {}, {}, {}))
    after: _Schema = field(repr=False, default_factory=lambda: _Schema({}, {}, {}, {}, {}))
    # By table: the locks at the end of its transaction, and the rows that it has changed.
    locks: dict[str, set[str]] = field(default_factory=dict)
    changed: dict[str, int] = field(default_factory=dict)
    # The slowest statements.
    statements: list[tuple[float, str]] = field(default_factory=list)

    def is_big(self, table: str) -> bool:
        return self.before.rows.get(table, 0) >= BIG


# With these nobody can save anything in the table. With the last one nobody can even read it.
_HEAVY = ("ShareLock", "ShareRowExclusiveLock", "ExclusiveLock", "AccessExclusiveLock")


@contextmanager
def _watching(seen: Seen) -> Iterator[None]:
    started: list[float] = [0.0]

    def begins(*_: Any) -> None:
        started[0] = time.perf_counter()

    def ends(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        took = time.perf_counter() - started[0]
        seen.statements.append((took, " ".join(statement.split())[:100]))

    def commits(connection: Connection) -> None:
        cursor = connection.connection.cursor()
        cursor.execute(
            f"SELECT c.relname, l.mode {_PUBLIC} JOIN pg_locks l ON l.relation = c.oid"
            " WHERE l.pid = pg_backend_pid() AND c.relkind = 'r'"
        )
        for table, mode in cursor.fetchall():
            if mode in _HEAVY:
                seen.locks.setdefault(table, set()).add(mode)
        cursor.execute(
            "SELECT relname, n_tup_upd + n_tup_del FROM pg_stat_xact_user_tables"
            " WHERE n_tup_upd + n_tup_del > 0"
        )
        for table, count in cursor.fetchall():
            seen.changed[table] = seen.changed.get(table, 0) + count

    listeners = (
        ("before_cursor_execute", begins),
        ("after_cursor_execute", ends),
        ("commit", commits),
    )
    for name, listener in listeners:
        event.listen(Engine, name, listener)
    try:
        yield
    finally:
        for name, listener in listeners:
            event.remove(Engine, name, listener)


def watch(url: str, *, back_to: str, script: Config | None = None) -> list[Seen]:
    """Takes the filled database back, and then runs each migration by itself."""
    script = script or _script(url)
    command.downgrade(script, back_to)
    engine = create_engine(url, poolclass=NullPool)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("ANALYZE"))
    engine.dispose()
    found = []
    newer = ScriptDirectory.from_config(script).iterate_revisions("head", back_to)
    for revision in reversed([one.revision for one in newer]):
        seen = Seen(revision, before=_schema(url))
        with _watching(seen):
            started = time.perf_counter()
            command.upgrade(script, revision)
            seen.seconds = time.perf_counter() - started
        seen.after = _schema(url)
        seen.statements.sort(reverse=True)
        found.append(seen)
    return found


def broken_rules(seen: Seen) -> list[str]:
    """What would stop people who work, or a version of the app that is still running."""
    before, after = seen.before, seen.after
    broken = []
    for table in before.files:
        if table not in after.files:
            broken.append(f"{table}: is gone, and the old app still uses it")
        elif seen.is_big(table) and before.files[table] != after.files[table]:
            broken.append(f"{table}: is written anew, and nobody can use it meanwhile")
    for name, table in after.indexes.items():
        if name not in before.indexes and seen.is_big(table) and seen.locks.get(table):
            broken.append(f"{table}: index {name} without CONCURRENTLY")
    for name, table in after.rules.items():
        if name not in before.rules and seen.is_big(table):
            broken.append(f"{table}: rule {name} without NOT VALID")
    for table, count in seen.changed.items():
        if seen.is_big(table) and count >= BIG:
            broken.append(f"{table}: {count} rows are changed in one step")
    for (table, column), (can_be_empty, has_default) in after.columns.items():
        if table not in before.files:
            continue
        old = before.columns.get((table, column))
        if old is None and not can_be_empty and not has_default:
            broken.append(f"{table}.{column}: the old app cannot save a row without it")
        elif old is not None and not can_be_empty and old[0]:
            broken.append(f"{table}.{column}: must not be empty any more")
        elif old is not None and old[1] and not has_default and not can_be_empty:
            broken.append(f"{table}.{column}: has lost its default, and the old app needs it")
    broken += [
        f"{table}.{column}: is gone, and the old app still uses it"
        for table, column in before.columns
        if table in after.files and (table, column) not in after.columns
    ]
    return sorted(broken)


# --- By hand --------------------------------------------------------------------------------


def _main() -> int:
    parser = argparse.ArgumentParser(prog="python -m devtools.much_data")
    parser.add_argument("--complaints", type=int, default=200_000)
    parser.add_argument("--back-to", default="0037", help="measure the migrations after this one")
    options = parser.parse_args()
    server = make_url(Settings().database_url.get_secret_value())
    name = f"fieldops_much_{uuid4().hex[:8]}"
    url = server.set(database=name).render_as_string(hide_password=False)
    admin = create_engine(server, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}" TEMPLATE template0'))
        command.upgrade(_script(url), "head")
        setup_checkpointer(Settings(database_url=SecretStr(url)))
        started = time.perf_counter()
        fill(url, complaints=options.complaints)
        with admin.connect() as connection:
            size = connection.scalar(text(f"SELECT pg_size_pretty(pg_database_size('{name}'))"))
        print(f"{options.complaints} complaints, {size}, {time.perf_counter() - started:.0f} s")
        for seen in watch(url, back_to=options.back_to):
            print(f"{seen.revision}  {seen.seconds:7.2f} s")
            for table, locks in sorted(seen.locks.items()):
                if seen.is_big(table):
                    print(f"        {table}: {', '.join(sorted(locks))}")
            for rule in broken_rules(seen):
                print(f"        ! {rule}")
            for took, statement in seen.statements[:3]:
                if took > 0.25:
                    print(f"        {took:.2f} s  {statement}")
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(_main())
