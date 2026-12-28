"""Somebody asks for their data to be deleted (ADR 0016, Doc 11 §17.2).

A life of a complaint over HTTP, in which every text has a mark. Then all tables and files are
searched for the marks, the name, the address and the number.
"""
# ruff: noqa: S608 - only names of our own tables

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from app.commands.__main__ import run
from app.commands.erase import _code
from app.domain.organizations.enums import Role
from app.domain.retention.requests import ErasureKind, Traces
from app.infrastructure.database.base import Base
from app.infrastructure.retention.erasing import Eraser
from app.infrastructure.storage.local import LocalFileStorage
from tests.integration.servers import Server, new_server, own_redis
from tests.integration.test_imports import Imports
from tests.integration.test_intake import key
from tests.integration.world import build_world

pytestmark = pytest.mark.integration
ADMIN, CUSTOMER, TECHNICIAN = Role.ADMIN, Role.CUSTOMER, Role.TECHNICIAN


def ok(response: Any) -> Any:
    assert response.is_success, response.text
    return response.json() if response.content else None


class Life:
    """What people have typed, by who it was."""

    def __init__(self, server: Server) -> None:
        self.server = server
        self.typed: dict[str, str] = {}

    def by(self, who: str) -> str:
        mark = f"{who}-says-{len(self.typed):02d}"
        self.typed[mark] = who
        return f"{mark} and more"

    def of(self, *who: str) -> set[str]:
        return {mark for mark, one in self.typed.items() if one in who}

    def places(self, *needles: str) -> dict[str, set[str]]:
        """In every column of every table, also of the workflow, and in the names and the contents
        of all files."""
        server, found = self.server, dict[str, set[str]]()
        columns = server.sql(
            "SELECT table_schema, table_name, column_name FROM information_schema.columns"
            " WHERE table_schema IN ('public', 'langgraph')"
        )
        for schema, table, column in columns:
            values = " ".join(
                str(value)
                for (value,) in server.sql(f'SELECT "{column}"::text FROM {schema}."{table}"')
                if value is not None
            ).casefold()
            for needle in needles:
                if needle.casefold() in values:
                    found.setdefault(needle, set()).add(f"{table}.{column}")
        for path in server.settings.storage_folder.rglob("*"):
            for needle in needles:
                if path.is_file() and needle.encode() in path.read_bytes():
                    found.setdefault(needle, set()).add("a file")
        return found


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    with own_redis(), new_server(tmp_path) as one:
        one.sql("UPDATE organizations SET created_at = now() - interval '1 year'")
        # The world has a colleague of the customer, who is a second admin too.
        one.sql(
            "DELETE FROM customer_account_members WHERE user_id IN (SELECT id FROM users"
            " WHERE display_name = 'Somebody')"
        )
        one.sql(
            "DELETE FROM organization_members WHERE user_id IN (SELECT id FROM users"
            " WHERE display_name = 'Somebody')"
        )
        _finish_all(one)
        yield one


def _user(server: Server, role: Role) -> dict[str, Any]:
    found: dict[str, Any] = ok(server.http(role, "/me"))["user"]
    return found


def _name(server: Server, role: Role, name: str, phone: str) -> UUID:
    user_id = UUID(_user(server, role)["id"])
    server.sql(
        "UPDATE users SET display_name = :name, phone = :phone WHERE id = :id",
        name=name,
        phone=phone,
        id=user_id,
    )
    return user_id


def live(life: Life) -> UUID:
    """From the first report to its end, with everything that somebody can type on the way."""
    server = life.server
    http, mail = server.http, server.mail
    created = ok(
        http(
            CUSTOMER,
            "/complaints",
            {
                "description": life.by("customer"),
                "symptoms": {"code": life.by("customer")},
                "confirm_not_duplicate": True,
            },
        )
    )
    complaint_id = UUID(created["complaint_id"])
    complaint = f"/complaints/{complaint_id}"
    ok(http(CUSTOMER, f"{complaint}/notes", {"body": life.by("customer")}))
    ok(server.files.to_complaint(complaint_id, name=f"{life.by('customer')}.jpg"))
    server.work()

    def decide(address: str = "decision", **body: Any) -> None:
        (waiting,) = ok(http(ADMIN, complaint))["pending_reviews"]
        review = f"/reviews/{waiting['review_id']}"
        body["expected_version"] = ok(http(ADMIN, review))["version"]
        ok(http(ADMIN, f"{review}/{address}", body))
        server.work()

    decide(decision="request_changes", comment=life.by("admin"))
    ((question, fields),) = server.sql(
        "SELECT id, fields FROM information_requests WHERE complaint_id = :id AND status = 'open'",
        id=complaint_id,
    )
    answers = {one["key"]: life.by("customer") for one in fields}
    ok(http(CUSTOMER, f"/information-requests/{question}/responses", {"answers": answers}))
    server.work()
    decide(decision="approve", comment=life.by("admin"))
    technician = str(mail.technician_id)
    decide(
        "assignment-decision",
        decision="approve",
        technician_id=technician,
        comment=life.by("admin"),
    )
    job = f"/work-orders/{mail.order(complaint_id).id}"

    def version(role: Role) -> int:
        return int(ok(http(role, job))["version"])

    release = {"reason": life.by("admin"), "expected_version": version(ADMIN)}
    ok(http(ADMIN, f"{job}/release", release))
    server.work()
    decide("assignment-decision", decision="approve", technician_id=technician)
    ok(http(TECHNICIAN, f"{job}/start", {"expected_version": version(TECHNICIAN)}))
    seen = {"observation_type": "observation", "description": life.by("technician")}
    ok(http(TECHNICIAN, f"{job}/observations", seen))
    blocked = {"reason": "no_access", "description": life.by("technician")}
    ok(http(TECHNICIAN, f"{job}/blockers", blocked))
    ok(server.files.to_job(complaint_id, name=f"{life.by('technician')}.jpg"))
    report = {
        "work_performed": [life.by("technician")],
        "observations": [life.by("technician")],
        "parts_used": [life.by("technician")],
        "outcome": "fixed",
        "technician_notes": life.by("technician"),
        "expected_version": version(TECHNICIAN),
    }
    ok(http(TECHNICIAN, f"{job}/completion", report))
    server.work()
    decide(
        decision="approve",
        comment=life.by("admin"),
        customer_report={"shown_observations": [0]},
    )
    ending = {
        "outcome": "not_fixed",
        "comment": life.by("customer"),
        "expected_version": ok(http(CUSTOMER, complaint))["version"],
    }
    ok(http(CUSTOMER, f"{complaint}/resolution", ending))
    server.work()
    cancel = {
        "reason_text": life.by("customer"),
        "expected_version": ok(http(CUSTOMER, complaint))["version"],
    }
    ok(http(CUSTOMER, f"{complaint}/cancel", cancel))
    server.work()
    _chat(life, complaint_id)
    assert ok(http(CUSTOMER, complaint))["status"] == "cancelled"
    return complaint_id


def _chat(life: Life, complaint_id: UUID) -> None:
    """Of the customer and of an admin, both about this complaint."""
    server = life.server
    for role in (CUSTOMER, ADMIN):
        chat, message = uuid4(), uuid4()
        user_id = _user(server, role)["id"]
        server.sql(
            "INSERT INTO conversations (id, organization_id, scope, role_context,"
            " created_by_user_id, channel, status, version, linked_complaint_id, title)"
            " SELECT :chat, organization_id, 'complaint', :role, :user, 'web', 'active', 1, id,"
            " :title FROM complaints WHERE id = :id",
            chat=chat,
            role=role.value,
            user=user_id,
            title=life.by(role.value),
            id=complaint_id,
        )
        server.sql(
            "INSERT INTO messages (id, organization_id, conversation_id, sequence, message_type,"
            " sender_user_id, content) SELECT :id, organization_id, id, 1, 'user', :user, :text"
            " FROM conversations WHERE id = :chat",
            id=message,
            chat=chat,
            user=user_id,
            text=life.by(role.value),
        )


def erase(server: Server, *arguments: str, capsys: pytest.CaptureFixture[str]) -> str:
    """Shows it first, and then does what is shown."""
    capsys.readouterr()
    assert run(["erase", *arguments], settings=server.settings) == 0
    shown = capsys.readouterr().out
    command = shown.rsplit("app.commands erase ", 1)[1].split()
    assert run(["erase", *command], settings=server.settings) == 0
    return shown + capsys.readouterr().out


# --- How somebody is found ----------------------------------------------------------------

_SARA = Traces(
    name="Sara Khan",
    emails=("s.khan+home@example.test",),
    phones=("+92 300 5550001",),
    others=("KHAN-7", "12 Mall Road, Lahore"),
)
_FOUND = (
    "Sara Khan",
    "sara  khan's pump",
    "(SARA KHAN)",
    "Sara\nKhan",
    "\nSara Khan",
    "Call\tSara Khan.",
    "to S.Khan+Home@Example.test, please",
    "+92 300 5550001",
    "0092-300-555-0001",
    "923005550001",
    "(+92) 300.5550001",
    "Customer khan-7:",
    "12 mall road,\nlahore",
    'She said "Sara Khan"',
)
_NOT_FOUND = (
    "Sarah Khan",
    "Sara Khanum",
    "Sara",
    "Khan",
    "sXkhan+home@example.test",
    "92300555000",
    "1923005550001",
    "KHAN-70",
    "112 Mall Road, Lahore",
)


@pytest.mark.parametrize("in_json", [False, True])
def test_how_somebody_is_found_in_the_words_of_others(db_engine: Engine, in_json: bool) -> None:
    question = text("SELECT CAST(:value AS text) ~* :pattern")
    pattern = "|".join(f"(?:{one})" for one in _SARA.patterns(in_json=in_json))
    with db_engine.connect() as connection:
        for value in (*_FOUND, *_NOT_FOUND):
            written = json.dumps({"a": value}, ensure_ascii=False) if in_json else value
            found = connection.scalar(question, {"value": written, "pattern": pattern})
            assert found is (value in _FOUND), value


@pytest.mark.parametrize(
    ("name", "phone", "replaced"),
    [("Khan", None, 0), ("Al Li", None, 0), ("Ali Raza", "12345", 1), ("سارہ خان", None, 1)],
)
def test_what_could_be_anybody_is_only_looked_for(
    name: str, phone: str | None, replaced: int
) -> None:
    traces = Traces(name=name, phones=() if phone is None else (phone,))
    assert len(traces.patterns()) == replaced
    assert len(traces.patterns(also_unclear=True)) == 1


# --- A customer's contact -----------------------------------------------------------------


def test_nothing_of_a_person_is_left(server: Server, capsys: pytest.CaptureFixture[str]) -> None:
    life = Life(server)
    user_id = _name(server, CUSTOMER, "Sara Khan", "+92 300 5550001")
    email = _user(server, CUSTOMER)["email"]
    clerk_id = server.world.clerk[CUSTOMER]
    complaint_id = live(life)
    # Others have written about her, in texts and in JSON, also over two lines.
    others = (
        "sara khan called",
        "ask Sara\nKhan (0092-300-5550001)",
        f"write to {email.upper()}",
        "Call +92 (300) 555-0001 now",
    )
    other = _another_complaint(server, others)
    before = life.places("Sara Khan", email, *life.of("customer"))
    assert set(before) == {"Sara Khan", email, *life.of("customer")}

    said = erase(server, "person", str(user_id), capsys=capsys)

    assert "Sara Khan" in said and "None is left" in said
    # Not one word, not the name, not the address, not the number.
    assert life.places("Sara Khan", "Sara\nKhan", "Sara", email, "5550001", "555-0001") == {}
    assert life.places(*life.of("customer")) == {}
    # What others have typed about her complaint went with it.
    assert life.places(*life.of("admin", "technician")) == {}
    assert "[deleted] called" in _texts(server, other)
    assert not [one for one in server.settings.storage_folder.rglob("*") if one.is_file()]

    # The complaint is still there, for everybody who works here.
    shown = ok(server.http(ADMIN, f"/complaints/{complaint_id}"))
    assert shown["reported_by"] == f"Deleted person {user_id.hex[:6]}"
    assert (shown["status"], shown["description"]) == ("cancelled", "")
    assert shown["content_deleted_at"] is not None
    # The audit points to a person without a name.
    assert server.sql("SELECT count(*) > 3 FROM audit_events WHERE actor_id = :id", id=user_id) == [
        (True,)
    ]

    # When she comes back, she is somebody new.
    account = server.sql("SELECT id FROM customer_accounts")[0][0]
    contact = {"name": "Sara Khan", "email": email}
    again = ok(server.http(ADMIN, f"/admin/customers/{account}/contacts", contact))
    assert (again["change"], again["id"] == str(user_id)) == ("created", False)

    # Nobody can sign in with it, and the account at Clerk goes too.
    assert server.http(CUSTOMER, "/me").status_code == 403
    assert server.clerk.deleted == []
    server.regular_jobs()
    assert clerk_id in server.clerk.deleted
    server.regular_jobs()
    assert server.clerk.deleted.count(clerk_id) == 1
    assert run(["erase", "list"], settings=server.settings) == 0
    assert "OPEN" not in capsys.readouterr().out


def _another_complaint(server: Server, texts: tuple[str, ...]) -> UUID:
    """Reported by somebody else, for the same customer. Its words stay."""
    user_id, complaint_id = uuid4(), uuid4()
    server.sql(
        "INSERT INTO users (id, email, display_name, status)"
        " VALUES (:id, 'omar@example.test', 'Omar Ali', 'active')",
        id=user_id,
    )
    server.sql(
        "INSERT INTO complaints (id, organization_id, reference, customer_account_id,"
        " created_by_user_id, description, summary, symptoms, status, version, priority,"
        " reopen_count) SELECT :id, organization_id, 'FO-77', customer_account_id, :user, :a, :b,"
        " CAST(:c AS jsonb), 'approved', 1, 'normal', 0 FROM complaints LIMIT 1",
        id=complaint_id,
        user=user_id,
        a=texts[0],
        b=texts[2],
        c=json.dumps({"who": texts[1], "how": texts[3]}),
    )
    return complaint_id


def _texts(server: Server, complaint_id: UUID) -> str:
    ((a, b, c),) = server.sql(
        "SELECT description, summary, symptoms::text FROM complaints WHERE id = :id",
        id=complaint_id,
    )
    return f"{a} {b} {c}"


def test_what_a_colleague_has_reported_stays_without_their_words(
    server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    user_id = _name(server, CUSTOMER, "Sara Khan", "+92 300 5550001")
    other = _another_complaint(server, ("The pump.", "x", "y", "z"))
    note = {"body": "I hear it at night."}
    ok(server.http(CUSTOMER, f"/complaints/{other}/notes", note))
    ok(server.files.to_complaint(other, name="mine.jpg"))

    erase(server, "person", str(user_id), capsys=capsys)

    assert "The pump." in _texts(server, other)
    assert server.sql("SELECT count(*) FROM complaint_notes") == [(0,)]
    assert server.sql("SELECT count(*) FROM evidence_items WHERE complaint_id = :i", i=other) == [
        (0,)
    ]


# --- Technicians and admins ---------------------------------------------------------------


def test_a_technician_goes_and_the_work_stays_without_a_name(
    server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    life = Life(server)
    user_id = _name(server, TECHNICIAN, "Bilal Ahmed", "+92 300 5550002")
    leave = {
        "starts_at": "2030-01-01T08:00:00Z",
        "ends_at": "2030-01-02T08:00:00Z",
        "kind": "sick",
        "note": "A broken arm",
    }
    ok(server.http(TECHNICIAN, "/technician/time-off", leave))
    complaint_id = live(life)
    server.sql("UPDATE technician_assignments SET status = 'completed'")

    erase(server, "person", str(user_id), capsys=capsys)

    assert life.places("Bilal", "5550002", "A broken arm") == {}
    for table in ("skills", "regions", "work_hours", "time_off"):
        assert server.sql(f"SELECT count(*) FROM technician_{table}") == [(0,)], table
    # It is about the equipment of a customer, and goes when the complaint is old.
    assert set(life.places(*life.of("technician"))) == life.of("technician")
    job = ok(server.http(ADMIN, f"/work-orders/{server.mail.order(complaint_id).id}"))
    assert "Bilal" not in json.dumps(job)
    assert server.http(TECHNICIAN, "/me").status_code == 403


def test_who_is_still_needed_cannot_go(server: Server, capsys: pytest.CaptureFixture[str]) -> None:
    http = server.http
    created = ok(
        http(CUSTOMER, "/complaints", {"description": "It drips.", "confirm_not_duplicate": True})
    )
    server.sql("UPDATE technician_assignments SET status = 'active'")
    before = _snapshot(server)
    for role, why in (
        (CUSTOMER, created["display_reference"]),
        (TECHNICIAN, "WO-1"),
        (ADMIN, "last active admin"),
    ):
        user_id = str(_user(server, role)["id"])
        assert run(["erase", "person", user_id], settings=server.settings) == 0
        shown = capsys.readouterr().out
        assert "NOT possible yet" in shown and why in shown
        assert "--yes" not in shown
    subject = Eraser(server.factory, LocalFileStorage(server.settings.storage_folder)).look(
        ErasureKind.PERSON, UUID(_user(server, CUSTOMER)["id"]), None
    )
    arguments = ["erase", "person", str(subject.record_id), "--yes", _code(subject)]
    assert run(arguments, settings=server.settings) == 1
    assert _snapshot(server) == before


def _snapshot(server: Server) -> dict[str, list[Any]]:
    return {
        name: sorted(row for (row,) in server.sql(f'SELECT t::text FROM "{name}" t'))
        for name in Base.metadata.tables
    }


def test_only_who_has_seen_it_can_say_yes(
    server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    user_id = str(_user(server, CUSTOMER)["id"])
    assert run(["erase", "person", user_id], settings=server.settings) == 0
    code = capsys.readouterr().out.rsplit("--yes ", 1)[1].strip()
    before = _snapshot(server)
    wrong = "000000" if code != "000000" else "111111"
    assert run(["erase", "person", user_id, "--yes", wrong], settings=server.settings) == 1
    assert _snapshot(server) == before
    # Something has changed since then.
    server.sql("DELETE FROM evidence_items")
    server.sql("UPDATE users SET display_name = 'Another Name' WHERE id = :id", id=user_id)
    assert run(["erase", "person", user_id, "--yes", code], settings=server.settings) == 1


def _finish_all(server: Server) -> None:
    server.sql(
        "UPDATE complaints SET status = 'completed', status_changed_at = now(),"
        " completed_at = now(), closed_by = 'customer'"
    )
    server.sql("UPDATE technician_assignments SET status = 'completed'")


# --- Several organizations ----------------------------------------------------------------


def test_another_organization_keeps_the_person(
    server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    other = build_world(server.factory)
    user_id = _name(server, CUSTOMER, "Sara Khan", "+92 300 5550001")
    server.sql(
        "UPDATE customer_account_members SET user_id = :sara WHERE organization_id = :other",
        sara=user_id,
        other=other.organization_id,
    )
    assert run(["erase", "person", str(user_id)], settings=server.settings) == 1
    assert "several organizations" in capsys.readouterr().err

    here = server.world.organization_id
    erase(server, "person", str(user_id), "--organization", str(here), capsys=capsys)

    # There she is as before, and can sign in.
    assert server.sql("SELECT display_name, status FROM users WHERE id = :id", id=user_id) == [
        ("Sara Khan", "active")
    ]
    assert ok(server.http(CUSTOMER, "/me"))["user"]["id"] == str(user_id)
    # Here her records belong to nobody, and only the audit has the old ID.
    users = {
        f"{table.name}.{column.name}"
        for table in Base.metadata.tables.values()
        for column in table.columns
        if any(link.column.table.name == "users" for link in column.foreign_keys)
        and "organization_id" in table.columns
        and server.sql(
            f'SELECT 1 FROM "{table.name}" WHERE "{column.name}" = :id AND organization_id = :here'
            " LIMIT 1",
            id=user_id,
            here=here,
        )
    }
    assert users == {"audit_events.actor_id"}
    server.regular_jobs()
    assert server.clerk.deleted == []


# --- A whole customer ---------------------------------------------------------------------


def test_nothing_of_a_customer_is_left(server: Server, capsys: pytest.CaptureFixture[str]) -> None:
    life = Life(server)
    http = server.http
    _name(server, CUSTOMER, "Sara Khan", "+92 300 5550001")
    account_id = server.sql("SELECT id FROM customer_accounts")[0][0]
    server.sql(
        "UPDATE customer_accounts SET name = 'Khan Trading House', account_ref = 'KHAN-7',"
        " contact_email = 'office@khan.example', contact_phone = '+92 42 5550003',"
        " address = '12 Mall Road, Lahore'"
    )
    server.sql(
        "UPDATE assets SET site_address = '12 Mall Road, Lahore', location = 'Behind the shop',"
        " serial_number = 'SN-4711-X', notes = 'Ask Mr. Khan for the key'"
    )
    live(life)
    imported = _import(server, "assets", "asset_ref,account_ref,asset_type\nA-1,KHAN-7,PUMP\n")

    said = erase(server, "customer", str(account_id), capsys=capsys)

    assert "contact persons who belong to nobody else" in said
    gone = (
        "Khan", "office@khan.example", "5550003", "Mall Road", "Behind the shop", "SN-4711-X",
        "Sara", "5550001", *life.typed,
    )  # fmt: skip
    assert life.places(*gone) == {}
    name = f"Deleted customer {account_id.hex[:6]}"
    listed = ok(http(ADMIN, "/admin/customers"))["items"]
    assert [one["name"] for one in listed] == [name]
    assert server.sql("SELECT count(*) FROM erasures WHERE finished_at IS NOT NULL") == [(3,)]
    assert server.sql(
        "SELECT file_name, purged_at IS NOT NULL FROM import_jobs WHERE id = :id", id=imported
    ) == [("(deleted)", True)]
    # The admin can add the same customer again: it is a new one.
    again = {"account_ref": "KHAN-7", "name": "Khan Trading House"}
    assert ok(http(ADMIN, "/admin/customers", again))["change"] == "created"


def _import(server: Server, type_: str, content: str) -> UUID:
    imports = Imports(server.http, server.factory, server.services)
    import_id = imports.checked(content.encode(), type_)
    ok(server.http(ADMIN, f"/admin/imports/{import_id}/cancel", {}, key=key()))
    return UUID(import_id)


# --- Breaking off -------------------------------------------------------------------------


def test_what_breaks_off_is_finished_by_the_regular_job(
    server: Server, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    life = Life(server)
    user_id = _name(server, CUSTOMER, "Sara Khan", "+92 300 5550001")
    live(life)
    assert run(["erase", "person", str(user_id)], settings=server.settings) == 0
    code = capsys.readouterr().out.rsplit("--yes ", 1)[1].strip()

    def fail(*_: Any) -> None:
        raise RuntimeError("the disk is away")

    with monkeypatch.context() as patch:
        patch.setattr(LocalFileStorage, "delete", fail)
        with pytest.raises(RuntimeError):
            run(["erase", "person", str(user_id), "--yes", code], settings=server.settings)
    # Already now nobody signs in with it.
    assert server.http(CUSTOMER, "/me").status_code == 403
    assert life.places("Sara Khan")

    server.regular_jobs()

    assert life.places("Sara", *life.of("customer")) == {}
    assert server.sql("SELECT count(*) FROM erasures WHERE provider_done_at IS NULL") == [(0,)]


def test_one_that_fails_does_not_hold_up_the_others(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two people have asked. The first one cannot be deleted at the moment."""
    first, second = UUID(_user(server, CUSTOMER)["id"]), UUID(_user(server, TECHNICIAN)["id"])
    for user_id, hours in ((first, 2), (second, 1)):
        server.sql(
            "INSERT INTO erasures (id, organization_id, kind, record_id, requested_at)"
            " VALUES (gen_random_uuid(), :organization, 'person', :user,"
            " now() - make_interval(hours => :ago))",
            organization=server.world.organization_id,
            user=user_id,
            ago=hours,
        )
    broken = server.sql("SELECT id FROM erasures WHERE record_id = :id", id=first)[0][0]
    still_open = "SELECT record_id FROM erasures WHERE finished_at IS NULL"
    normal = Eraser.carry_out

    def fail(self: Eraser, erasure_id: UUID) -> Any:
        if erasure_id == broken:
            raise RuntimeError("the disk is away")
        return normal(self, erasure_id)

    with monkeypatch.context() as patch:
        patch.setattr(Eraser, "carry_out", fail)
        server.regular_jobs()
    assert server.sql(still_open) == [(first,)]

    server.regular_jobs()
    assert server.sql(still_open) == []


# --- At Clerk -----------------------------------------------------------------------------


def test_an_account_that_somebody_uses_again_stays(
    server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    """Invited again before the worker came, and signed in with the same account."""
    user_id = _name(server, CUSTOMER, "Sara Khan", "+92 300 5550001")
    clerk_id = server.world.clerk[CUSTOMER]
    server.clerk.available = False
    erase(server, "person", str(user_id), capsys=capsys)
    server.regular_jobs()
    assert run(["erase", "list"], settings=server.settings) == 0
    assert "at Clerk: OPEN" in capsys.readouterr().out
    server.sql(
        "INSERT INTO users (id, email, display_name, status, clerk_user_id)"
        " VALUES (gen_random_uuid(), 'sara@example.test', 'Sara Khan', 'active', :clerk)",
        clerk=clerk_id,
    )
    server.clerk.available = True

    server.regular_jobs()

    assert server.clerk.deleted == []
    assert server.sql("SELECT count(*) FROM erasures WHERE provider_done_at IS NULL") == [(0,)]


def test_an_invitation_goes_too(server: Server, capsys: pytest.CaptureFixture[str]) -> None:
    user_id = UUID(_user(server, TECHNICIAN)["id"])
    server.sql(
        "UPDATE user_invitations SET status = 'sent', sent_at = now(), accepted_at = NULL,"
        " expires_at = now() + interval '5 days', clerk_invitation_id = 'inv_7'"
        " WHERE user_id = :id",
        id=user_id,
    )
    email = _user(server, TECHNICIAN)["email"]
    erase(server, "person", str(user_id), capsys=capsys)
    assert server.sql("SELECT status, email LIKE '%.invalid' FROM user_invitations") == [
        ("revoked", True)
    ]
    assert Life(server).places(email) == {}
    server.regular_jobs()
    assert "inv_7" in server.clerk.deleted


def test_without_the_list_nothing_is_deleted(
    server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    """The folder of the backups cannot be used. A restore would bring everything back."""
    user_id = str(_user(server, CUSTOMER)["id"])
    assert run(["erase", "person", user_id], settings=server.settings) == 0
    code = capsys.readouterr().out.rsplit("--yes ", 1)[1].strip()
    folder = server.settings.backup_folder
    assert folder is not None
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "erasures").write_text("this is a file", encoding="utf-8")
    before = _snapshot(server)

    assert run(["erase", "person", user_id, "--yes", code], settings=server.settings) == 1
    assert "a restore would not know it" in capsys.readouterr().err
    assert _snapshot(server) == before
