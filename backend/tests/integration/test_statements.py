"""How often a page asks the database (ADR 0016).

A list that asks again for each of its rows is fast with the few rows of a test, and slow for the
person with the most work. The job list of a technician needed 291 statements for 25 jobs. So each
list is asked for 2 rows and for 25, and must need the same number of statements.

A new list without a row in ``LISTS`` fails, and so does any page that is not known here.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, event, text

from app.api.auth import build_auth
from app.config import AppEnv, Settings
from app.infrastructure.checkpointing.factory import setup_checkpointer
from app.infrastructure.observability.context import current_request_id
from app.main import create_app
from devtools.much_data import clerk_id, fill, sign_everybody_in
from tests.clerk import build_verifier, claims, key_server, sign
from tests.integration.databases import alembic_config, temporary_database
from tests.integration.signin import KEY, FakeClerk
from tests.unit.test_authorization_guards import _routes

pytestmark = pytest.mark.integration

# Numbers of ``much_data``, all in one organization. The customer is the one with the most
# complaints.
ADMIN, TECHNICIAN, CUSTOMER = 0, 100, 200
# Signing in needs four of them. The page with the most shows one job with everything about it.
MOST = 25

# What the made-up data has too little of.
MORE = """
UPDATE customer_account_members SET customer_account_id = md5('ca0')::uuid
    WHERE id IN (SELECT md5('cm' || 4 * i)::uuid FROM generate_series(1, 40) i);
UPDATE notification_emails SET status = 'failed', reason = 'waited_too_long', sent_at = NULL
    WHERE id IN (SELECT md5('ne' || 4 * i)::uuid FROM generate_series(1, 60) i);
UPDATE notifications SET recipient_user_id = md5('usr200')::uuid
    WHERE complaint_id IN (SELECT id FROM complaints
    WHERE customer_account_id = md5('ca0')::uuid);
UPDATE complaints SET status = 'approved' WHERE id IN (SELECT id FROM complaints
    WHERE status = 'pending_admin_review' AND organization_id = md5('o0')::uuid LIMIT 30);
UPDATE work_orders SET status = 'assigned', scheduled_start = now(),
        scheduled_end = now() + interval '1 hour'
    WHERE id IN (SELECT work_order_id FROM technician_assignments
    WHERE technician_profile_id = md5('t100')::uuid) AND complaint_id <> :complaint_id;
INSERT INTO import_jobs (id, organization_id, type, status, file_name, storage_key,
        checksum_sha256, size_bytes, total_count, create_count, update_count, unchanged_count,
        warning_count, error_count, applied_count, created_by_user_id, attempts, version, ended_at)
    SELECT md5('imp' || i)::uuid, md5('o0')::uuid, 'skills', 'cancelled', 'a.csv', 'imports/' || i,
        repeat('0', 64), 9, 40, 40, 0, 0, 0, 0, 0, md5('usr0')::uuid, 1, 1, now()
    FROM generate_series(1, 40) i;
INSERT INTO import_rows (id, organization_id, import_job_id, row_number, natural_key, action,
        warnings, errors, raw_values)
    SELECT gen_random_uuid(), md5('o0')::uuid, md5('imp1')::uuid, 1 + i, 'S' || i, 'create', '[]',
        '[]', '{}'
    FROM generate_series(1, 40) i;
INSERT INTO knowledge_documents (id, organization_id, title, doc_type, audience, language, version)
    SELECT md5('more' || i)::uuid, md5('o0')::uuid, 'More ' || i, 'manual', 'technical', 'en', 1
    FROM generate_series(1, 40) i;
INSERT INTO knowledge_document_models (id, organization_id, document_id, manufacturer, model)
    SELECT gen_random_uuid(), md5('o0')::uuid, md5('more' || i)::uuid, 'Acme', 'M-' || g
    FROM generate_series(1, 40) i, generate_series(1, 2) g;
INSERT INTO knowledge_doc_versions (id, organization_id, document_id, number, status, file_name,
        storage_key, checksum_sha256, size_bytes, uploaded_by_user_id)
    SELECT md5('version' || i)::uuid, md5('o0')::uuid, md5('more' || i)::uuid, 1, 'quarantined',
        'm.pdf', 'knowledge/more-' || i, repeat(md5('more' || i), 2), 9, md5('usr0')::uuid
    FROM generate_series(1, 40) i;
INSERT INTO complaint_status_history (id, organization_id, complaint_id, previous_status,
        new_status, actor_type, actor_id)
    SELECT gen_random_uuid(), c.organization_id, c.id, 'approved', 'completed', 'user',
        md5('usr' || 4 * g)::uuid
    FROM complaints c, generate_series(0, 39) g WHERE c.id = :complaint_id;
"""


@dataclass(frozen=True)
class Pages:
    client: TestClient
    engine: Engine
    ids: dict[str, str]

    def get(self, path: str, person: int) -> tuple[Any, int]:
        """The answer, and how many statements it needed."""
        statements: list[str] = []

        def count(_: Any, __: Any, statement: str, *___: Any) -> None:
            # Every few seconds the API looks after its answers, with the same connections. That
            # belongs to no request.
            if current_request_id() is not None:
                statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", count)
        try:
            answer = self.client.get(
                f"/api/v1{path.format(**self.ids)}",
                headers={"Authorization": f"Bearer {sign(KEY, claims(clerk_id(person)))}"},
            )
        finally:
            event.remove(self.engine, "before_cursor_execute", count)
        assert answer.status_code == 200, (path, answer.text)
        assert statements, "no page works without the database"
        return answer.json(), len(statements)


@contextmanager
def _database() -> Iterator[tuple[str, dict[str, str]]]:
    with temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        setup_checkpointer(Settings(database_url=SecretStr(url), _env_file=None))
        # Enough of each kind, also for one technician and one customer.
        fill(url, complaints=4000, one_open_of=4)
        sign_everybody_in(url)
        engine = create_engine(url)
        ids: dict[str, str] = {}
        with engine.begin() as connection:
            for name, statement in _IDS.items():
                ids[name] = str(connection.execute(text(statement), ids).scalar_one())
            for statement in MORE.split(";\n"):
                if statement.strip():
                    connection.execute(text(statement), ids)
        engine.dispose()
        yield url, ids


_IDS = {
    # A finished job of this technician for this customer, with everything.
    "complaint_id": "SELECT c.id FROM complaints c JOIN work_orders w ON w.complaint_id = c.id"
    " JOIN technician_assignments a ON a.work_order_id = w.id"
    " WHERE a.technician_profile_id = md5('t100')::uuid AND c.status = 'completed'"
    " AND c.created_by_user_id = md5('usr200')::uuid ORDER BY c.id LIMIT 1",
    "work_order_id": "SELECT w.id FROM work_orders w WHERE w.complaint_id = :complaint_id",
    "request_id": "SELECT id FROM information_requests WHERE complaint_id = :complaint_id",
    "review_id": "SELECT id FROM approval_requests WHERE organization_id = md5('o0')::uuid"
    " AND status = 'pending' AND approval_type = 'report_review' LIMIT 1",
    "conversation_id": "SELECT id FROM conversations"
    " WHERE created_by_user_id = md5('usr200')::uuid LIMIT 1",
    "asset_id": "SELECT md5('as0')::uuid",
    "customer_id": "SELECT md5('ca0')::uuid",
    "technician_id": "SELECT md5('t100')::uuid",
    "import_id": "SELECT md5('imp1')::uuid",
    "document_id": "SELECT md5('kd0')::uuid",
    "version_id": "SELECT md5('kv0')::uuid",
}


@pytest.fixture(scope="module")
def pages() -> Iterator[Pages]:
    with _database() as (url, ids), key_server(KEY) as server:
        settings = Settings(app_env=AppEnv.TEST, database_url=SecretStr(url), _env_file=None)
        app = create_app(settings.model_copy(update={"requests_per_minute": 100_000}))
        app.state.auth = build_auth(build_verifier(server), FakeClerk(), app.state.session_factory)
        with TestClient(app) as client:
            yield Pages(client, app.state.engine, ids)


# Who opens it. Something after a question mark: only then there are enough rows.
LISTS: dict[str, tuple[int, ...]] = {
    "/me/assets": (CUSTOMER,),
    "/admin/members": (ADMIN,),
    "/admin/complaints": (ADMIN,),
    "/admin/complaints/unassigned": (ADMIN,),
    "/admin/complaints/overdue": (ADMIN,),
    "/admin/complaints/blocked": (ADMIN,),
    "/admin/work-orders": (ADMIN,),
    "/admin/complaints/{complaint_id}/possible-originals": (ADMIN,),
    "/complaints": (ADMIN, TECHNICIAN, CUSTOMER),
    "/complaints/{complaint_id}/timeline": (ADMIN, TECHNICIAN, CUSTOMER),
    "/reviews/pending": (ADMIN,),
    "/work-orders/assigned": (TECHNICIAN,),
    "/information-requests?status=answered": (CUSTOMER,),
    "/notifications": (CUSTOMER,),
    "/admin/emails/failed": (ADMIN,),
    "/conversations": (CUSTOMER,),
    "/conversations/{conversation_id}/messages": (CUSTOMER,),
    "/admin/skills": (ADMIN,),
    "/admin/regions": (ADMIN,),
    "/admin/asset-types": (ADMIN,),
    "/admin/technicians": (ADMIN,),
    "/admin/technicians/availability": (ADMIN,),
    "/admin/technicians/{technician_id}/time-off": (ADMIN,),
    "/technician/time-off": (TECHNICIAN,),
    "/admin/customers": (ADMIN,),
    "/admin/customers/{customer_id}/contacts": (ADMIN,),
    "/admin/assets": (ADMIN,),
    "/admin/invitations": (ADMIN,),
    "/admin/imports": (ADMIN,),
    "/admin/imports/{import_id}/rows": (ADMIN,),
    "/knowledge/documents": (ADMIN,),
}
OTHERS: dict[str, tuple[int, ...]] = {
    "/me": (ADMIN, TECHNICIAN, CUSTOMER),
    "/admin/complaints/statistics": (ADMIN,),
    "/admin/operations/summary": (ADMIN,),
    "/admin/setup/status": (ADMIN,),
    "/complaints/similar?asset_id={asset_id}": (CUSTOMER,),
    "/complaints/{complaint_id}": (ADMIN, TECHNICIAN, CUSTOMER),
    "/complaints/{complaint_id}/reports": (ADMIN, CUSTOMER),
    "/complaints/{complaint_id}/files": (ADMIN, TECHNICIAN, CUSTOMER),
    "/complaints/{complaint_id}/technician-recommendations": (ADMIN,),
    "/reviews/{review_id}": (ADMIN,),
    "/work-orders/{work_order_id}": (ADMIN, TECHNICIAN),
    "/work-orders/{work_order_id}/required-skills": (ADMIN,),
    "/technician/schedule": (TECHNICIAN,),
    "/information-requests/{request_id}": (CUSTOMER,),
    "/notifications/unread": (ADMIN, TECHNICIAN, CUSTOMER),
    "/conversations/{conversation_id}": (CUSTOMER,),
    "/admin/technicians/{technician_id}": (ADMIN,),
    "/admin/customers/{customer_id}": (ADMIN,),
    "/admin/assets/{asset_id}": (ADMIN,),
    "/admin/imports/{import_id}": (ADMIN,),
    "/knowledge/documents/{document_id}": (ADMIN,),
    "/knowledge/documents/{document_id}/versions/{version_id}/text": (ADMIN,),
}
# Files, a stream, and one row of a job that the app asks for while it waits.
NOT_HERE = {
    "/files/{file_id}/content",
    "/conversations/{conversation_id}/runs/{run_id}/events",
    "/admin/imports/templates/{import_type}",
    "/admin/imports/{import_id}/errors.csv",
    "/knowledge/documents/{document_id}/versions/{version_id}/file",
    "/operations/{operation_id}",
}


def _known(pages: dict[str, tuple[int, ...]]) -> set[str]:
    return {path.split("?")[0] for path in pages}


def test_every_page_is_here() -> None:
    asks = [
        route
        for route in _routes()
        if "GET" in (route.methods or ()) and not route.path.startswith("/health")
    ]
    lists = {
        route.path
        for route in asks
        if any(one.name == "limit" for one in route.dependant.query_params)
    }
    assert lists == _known(LISTS)
    assert {route.path for route in asks} - lists == _known(OTHERS) | NOT_HERE


@pytest.mark.parametrize(
    ("path", "person"), [(path, one) for path, people in LISTS.items() for one in people]
)
def test_a_longer_list_needs_no_more_statements(pages: Pages, path: str, person: int) -> None:
    sign = "&" if "?" in path else "?"
    pages.get(path, person)  # Only the first time, somebody is looked up at Clerk.
    few, statements = pages.get(f"{path}{sign}limit=2", person)
    many, more = pages.get(f"{path}{sign}limit=25", person)

    assert len(few["items"]) == 2
    assert len(many["items"]) >= 10
    assert more == statements
    assert more <= MOST


@pytest.mark.parametrize(
    ("path", "person"), [(path, one) for path, people in OTHERS.items() for one in people]
)
def test_a_page_asks_only_some_times(pages: Pages, path: str, person: int) -> None:
    pages.get(path, person)
    _, statements = pages.get(path, person)
    assert statements <= MOST
