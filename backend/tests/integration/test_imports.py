"""CSV imports: from the upload to the saved records, and everything that can go wrong."""

import csv
import io
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.application.files import FileMissingError
from app.application.imports import background
from app.application.imports.background import CLAIM_TIME, MAX_ATTEMPTS
from app.application.imports.events import APPLY_EVENT, CHECK_EVENT, IMPORT
from app.application.imports.rows import read_row
from app.common.types import ActionSource
from app.config import Settings
from app.domain.organizations.enums import MembershipStatus, Role
from app.domain.setup.imports import ImportProblem, ImportStatus, ImportType
from app.domain.technicians.enums import TechnicianStatus
from app.infrastructure.database.models import (
    Asset,
    AuditEvent,
    CustomerAccount,
    CustomerAccountMember,
    ImportJob,
    ImportRowRecord,
    OrganizationMember,
    OutboxEvent,
    Skill,
    TechnicianProfile,
    UserInvitation,
)
from app.infrastructure.outbox.dispatcher import OutboxDispatcher
from app.workers.jobs import (
    Envelope,
    Services,
    commit_import,
    direct_handlers,
    expire_imports,
    purge_import_data,
    resume_imports,
)
from tests.integration.signin import FakeClerk, call, error_code
from tests.integration.test_intake import Http, http, key
from tests.integration.world import World

__all__ = ["http"]

pytestmark = pytest.mark.integration
Factory = sessionmaker[Session]
ADMIN = Role.ADMIN
PATH = "/admin/imports"


def table(*rows: str) -> bytes:
    return ("\n".join(rows) + "\n").encode()


@dataclass
class Imports:
    http: Http
    session_factory: Factory
    services: Services

    @property
    def world(self) -> World:
        return self.http.world

    def send(
        self,
        content: bytes,
        kind: str = "skills",
        *,
        role: Role = ADMIN,
        name: str = "file.csv",
        content_type: str = "text/csv",
        headers: dict[str, str] | None = None,
        **fields: str,
    ) -> Any:
        return call(
            self.http.app,
            self.world.clerk[role],
            f"/api/v1{PATH}",
            method="POST",
            data={"type": kind, **fields},
            files={"file": (name, content, content_type)},
            headers={"Idempotency-Key": key()} if headers is None else headers,
        )

    def upload(self, content: bytes, kind: str = "skills") -> str:
        response = self.send(content, kind)
        assert response.status_code == 201, response.json()
        return str(response.json()["import_id"])

    def checked(self, content: bytes, kind: str = "skills") -> str:
        import_id = self.upload(content, kind)
        self.work()
        assert self.shown(import_id)["status"] == "validated", self.shown(import_id)
        return import_id

    def shown(self, import_id: str) -> dict[str, Any]:
        found: dict[str, Any] = self.http(ADMIN, f"{PATH}/{import_id}").json()
        return found

    def counts(self, import_id: str, *names: str) -> dict[str, int]:
        counts = self.shown(import_id)["counts"]
        return {name: counts[name] for name in names}

    def rows(self, import_id: str, query: str = "") -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = self.http(
            ADMIN, f"{PATH}/{import_id}/rows?limit=100&{query}"
        ).json()["items"]
        return found

    def problems(self, import_id: str) -> list[tuple[int, str, str | None]]:
        return [
            (row["number"], error["code"], error["column"])
            for row in self.rows(import_id)
            for error in row["errors"]
        ]

    def commit(self, import_id: str, **options: Any) -> Any:
        version = options.pop("version", None) or self.shown(import_id)["version"]
        body = {"expected_version": version}
        return self.http(ADMIN, f"{PATH}/{import_id}/commit", body, **options)

    def cancel(self, import_id: str, **options: Any) -> Any:
        return self.http(ADMIN, f"{PATH}/{import_id}/cancel", {}, **options)

    def applied(self, content: bytes, kind: str = "skills") -> str:
        import_id = self.checked(content, kind)
        assert self.commit(import_id).status_code == 202, self.rows(import_id)
        self.work()
        return import_id

    def dispatcher(self) -> OutboxDispatcher:
        return OutboxDispatcher(
            self.session_factory, direct_handlers(self.services), self.world.organization_id
        )

    def work(self) -> None:
        """Everything that is due now, as the dispatcher and the workers do it."""
        self.dispatcher().run_once()

    def later(self, delay: timedelta = CLAIM_TIME) -> None:
        """Time passes for the events and for the claims of workers."""
        with self.session_factory.begin() as session:
            session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.organization_id == self.world.organization_id)
                .values(available_at=OutboxEvent.available_at - delay)
            )
            session.execute(
                update(ImportJob)
                .where(ImportJob.organization_id == self.world.organization_id)
                .values(claimed_until=ImportJob.claimed_until - delay)
            )

    def job(self, import_id: str) -> ImportJob:
        with self.session_factory() as session:
            return session.get_one(ImportJob, UUID(import_id))

    def change(self, import_id: str, **values: Any) -> None:
        with self.session_factory.begin() as session:
            session.execute(
                update(ImportJob).where(ImportJob.id == UUID(import_id)).values(**values)
            )

    def number_of(self, model: Any) -> int:
        with self.session_factory() as session:
            statement = select(func.count()).where(
                model.organization_id == self.world.organization_id
            )
            return session.scalar(statement) or 0

    def skill(self, code: str) -> Skill | None:
        with self.session_factory() as session:
            return session.scalars(
                select(Skill).where(
                    Skill.organization_id == self.world.organization_id, Skill.code == code
                )
            ).one_or_none()

    def envelope(self, import_id: str, event_type: str) -> Envelope:
        with self.session_factory() as session:
            event_id = session.scalars(
                select(OutboxEvent.id)
                .where(
                    OutboxEvent.aggregate_id == UUID(import_id),
                    OutboxEvent.event_type == event_type,
                )
                .order_by(OutboxEvent.created_at.desc())
                .limit(1)
            ).one()
        return Envelope(
            event_id=event_id,
            organization_id=self.world.organization_id,
            record_id=UUID(import_id),
            attempt=1,
        )

    def audit(self, *actions: str) -> list[AuditEvent]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(AuditEvent)
                    .where(
                        AuditEvent.organization_id == self.world.organization_id,
                        AuditEvent.action.in_(actions),
                    )
                    .order_by(AuditEvent.created_at)
                )
            )


@pytest.fixture
def imports(
    http: Http, clerk: FakeClerk, session_factory: Factory, db_settings: Settings
) -> Imports:
    services = Services.build(db_settings, session_factory=session_factory, provider=clerk)
    return Imports(http, session_factory, services)


SKILLS = table("code,name,description", "S-1,Pumps,All pumps", "S-2,Valves,", "S-3,Fans,")


def everything(unique: str) -> dict[str, bytes]:
    """One small file for each type, in the load order."""
    return {
        "skills": table("code,name", "COOL,Cooling", "POWER,Power"),
        "regions": table("code,name", "SOUTH,South"),
        "asset_types": table(
            "code,name,required_skills,preferred_skills", "COLD,Cold room,COOL,POWER"
        ),
        "technicians": table(
            "employee_ref,name,email,regions,skills,work_days,work_start,work_end",
            f"T-77,Omar Rauf,omar-{unique}@example.test,SOUTH,COOL:expert;POWER:qualified,"
            "MON;TUE,08:00,16:00",
        ),
        "customers": table("account_ref,name", "K-1,Lake Hotel", "K-2,Hill Hotel"),
        "contacts": table(
            "account_ref,name,email,phone",
            f"K-1,Lena Voss,lena-{unique}@example.test,+49 1",
            f"K-2,Lena Voss,lena-{unique}@example.test,+49 1",
        ),
        "assets": table(
            "asset_ref,account_ref,asset_type,region,serial_number,install_date",
            "M-1,K-1,COLD,SOUTH,SN1,2024-05-31",
            "M-2,K-2,COLD,,,",
        ),
    }


# --- The way that everything goes well ----------------------------------------------------


def test_a_whole_organization_is_imported_and_the_same_files_again_change_nothing(
    imports: Imports,
) -> None:
    files = everything(uuid4().hex[:8])
    assert list(files) == [kind.value for kind in ImportType]
    invitations = imports.number_of(UserInvitation)

    for kind, content in files.items():
        import_id = imports.applied(content, kind)
        shown = imports.shown(import_id)
        rows = content.count(b"\n") - 1
        assert (shown["status"], shown["counts"]["applied"]) == ("completed", rows), kind
        assert {row["applied"] for row in imports.rows(import_id)} == {True}

    for kind, content in files.items():
        again = imports.shown(imports.checked(content, kind))
        assert again["counts"]["unchanged"] == again["counts"]["total"], kind
        assert again["allowed_actions"] == ["cancel"]

    # Nobody is invited by an import.
    assert imports.number_of(UserInvitation) == invitations
    with imports.session_factory() as session:
        contacts = session.scalars(
            select(CustomerAccountMember.status).where(
                CustomerAccountMember.organization_id == imports.world.organization_id,
                CustomerAccountMember.status == MembershipStatus.INVITED,
            )
        ).all()
        technician = session.scalars(
            select(TechnicianProfile).where(
                TechnicianProfile.organization_id == imports.world.organization_id,
                TechnicianProfile.employee_ref == "T-77",
            )
        ).one()
    assert len(contacts) == 2
    assert technician.status is TechnicianStatus.ACTIVE


def test_the_check_changes_nothing(imports: Imports) -> None:
    import_id = imports.checked(SKILLS)

    shown = imports.shown(import_id)
    assert shown["counts"] == {
        "total": 3,
        "create": 3,
        "update": 0,
        "unchanged": 0,
        "warning": 0,
        "error": 0,
        "applied": 0,
    }
    assert shown["allowed_actions"] == ["commit", "cancel"]
    assert [(row["number"], row["key"]) for row in imports.rows(import_id)] == [
        (2, "S-1"),
        (3, "S-2"),
        (4, "S-3"),
    ]
    assert imports.skill("S-1") is None
    assert imports.audit("skill.created") == []


def test_it_is_applied_as_the_admin_who_confirmed_it(imports: Imports) -> None:
    import_id = imports.applied(SKILLS)

    created = imports.audit("skill.created")
    assert len(created) == 3
    assert {event.actor_id for event in created} == {imports.job(import_id).committed_by_user_id}
    assert {event.source for event in created} == {ActionSource.WORKER}
    assert {event.request_id for event in created} == {f"import-{import_id}"}
    (summary,) = imports.audit("import.committed")
    assert summary.resource_id == UUID(import_id)


def test_an_empty_cell_changes_nothing(imports: Imports) -> None:
    imports.applied(SKILLS)
    import_id = imports.applied(table("code,name,description", "S-1,Big pumps,"))

    assert imports.counts(import_id, "update", "applied") == {"update": 1, "applied": 1}
    skill = imports.skill("S-1")
    assert skill is not None
    assert (skill.name, skill.description) == ("Big pumps", "All pumps")


def test_good_rows_are_applied_and_the_errors_file_can_be_corrected(imports: Imports) -> None:
    import_id = imports.checked(
        table("code,name,active", "S-1,Pumps,maybe", "S-2,Valves,yes", "S-2,Fans,yes", ",Belts,")
    )
    assert imports.problems(import_id) == [
        (2, "INVALID_VALUE", "active"),
        (4, "DUPLICATE_ROW", "code"),
        (5, "REQUIRED", "code"),
    ]
    assert [row["number"] for row in imports.rows(import_id, "action=error")] == [2, 4, 5]

    assert imports.commit(import_id).status_code == 202
    imports.work()
    shown = imports.shown(import_id)
    assert (shown["status"], shown["allowed_actions"]) == (
        "completed_with_errors",
        ["download_errors"],
    )
    assert imports.skill("S-1") is None
    assert imports.skill("S-2") is not None

    errors = imports.http(ADMIN, f"{PATH}/{import_id}/errors.csv")
    assert errors.headers["content-disposition"] == 'attachment; filename="skills-errors.csv"'
    assert errors.headers["x-content-type-options"] == "nosniff"
    rows = list(csv.DictReader(io.StringIO(errors.content.decode("utf-8-sig"))))
    assert [row["error_code"] for row in rows] == ["INVALID_VALUE", "DUPLICATE_ROW", "REQUIRED"]
    corrected = errors.content.replace(b"maybe", b"yes")
    again = imports.applied(corrected)
    assert imports.counts(again, "applied", "error")["applied"] >= 1
    assert imports.skill("S-1") is not None


def test_a_formula_in_the_errors_file_is_text(imports: Imports) -> None:
    import_id = imports.checked(table("code,name,active", "S-1,=1+1,maybe"))

    content = imports.http(ADMIN, f"{PATH}/{import_id}/errors.csv").content.decode("utf-8-sig")

    assert "'=1+1" in content
    again = imports.applied(content.replace("maybe", "yes").encode())
    assert imports.shown(again)["status"] == "completed"
    skill = imports.skill("S-1")
    assert skill is not None
    assert skill.name == "=1+1"


def test_references_are_only_found_in_the_own_organization(imports: Imports, org_b: World) -> None:
    with imports.session_factory.begin() as session:
        session.add(
            CustomerAccount(
                organization_id=org_b.organization_id, account_ref="FOREIGN", name="Not yours"
            )
        )
    import_id = imports.checked(
        table("asset_ref,account_ref,asset_type", "M-1,FOREIGN,PUMP", "M-2,K-9,NOPE"), "assets"
    )

    assert imports.problems(import_id) == [
        (2, "UNKNOWN_REFERENCE", "account_ref"),
        (3, "UNKNOWN_REFERENCE", "account_ref"),
    ]
    refused = imports.commit(import_id)
    assert error_code(refused) == (409, "IMPORT_NOT_VALIDATED")


def test_the_template_is_refused_as_it_is_but_fits_the_import(imports: Imports) -> None:
    for kind in ImportType:
        template = imports.http(ADMIN, f"{PATH}/templates/{kind.value}")
        assert template.headers["content-type"].startswith("text/csv")
        import_id = imports.checked(template.content, kind.value)
        assert (2, "EXAMPLE_ROW", None) in imports.problems(import_id), kind


# --- Between the preview and the result ---------------------------------------------------


def test_a_record_that_changed_after_the_preview_is_not_overwritten(imports: Imports) -> None:
    imports.applied(SKILLS)
    import_id = imports.checked(table("code,name", "S-1,From the file", "S-2,Also from the file"))
    skill = imports.skill("S-1")
    assert skill is not None
    imports.http(
        ADMIN,
        f"/admin/skills/{skill.id}",
        {"name": "By hand", "expected_version": skill.version},
        method="PATCH",
    )

    imports.commit(import_id)
    imports.work()

    assert imports.problems(import_id) == [(2, "CHANGED_SINCE_PREVIEW", None)]
    assert imports.counts(import_id, "applied", "error") == {"applied": 1, "error": 1}
    after = imports.skill("S-1")
    assert after is not None
    assert after.name == "By hand"


def test_somebody_who_is_no_longer_an_admin_applies_nothing(imports: Imports) -> None:
    import_id = imports.checked(SKILLS)
    imports.commit(import_id)
    with imports.session_factory.begin() as session:
        session.execute(
            update(OrganizationMember)
            .where(
                OrganizationMember.organization_id == imports.world.organization_id,
                OrganizationMember.user_id == imports.job(import_id).committed_by_user_id,
            )
            .values(status=MembershipStatus.INACTIVE)
        )
    imports.work()

    job = imports.job(import_id)
    assert (job.status, job.problem) == (ImportStatus.FAILED, ImportProblem.NOT_AN_ADMIN)
    assert imports.skill("S-1") is None


def test_it_can_be_cancelled_before_but_not_after_the_confirmation(imports: Imports) -> None:
    waiting = imports.upload(SKILLS)
    assert imports.cancel(waiting).status_code == 200
    imports.work()
    assert imports.shown(waiting)["status"] == "cancelled"
    assert imports.rows(waiting) == []

    checked = imports.checked(SKILLS)
    assert imports.cancel(checked).status_code == 200
    assert error_code(imports.commit(checked)) == (409, "IMPORT_NOT_VALIDATED")

    confirmed = imports.checked(SKILLS)
    imports.commit(confirmed)
    assert error_code(imports.cancel(confirmed)) == (409, "INVALID_STATE_TRANSITION")


def test_only_one_import_of_a_type_is_applied_at_a_time(imports: Imports) -> None:
    first, second = imports.checked(SKILLS), imports.checked(table("code,name", "S-9,Belts"))
    regions = imports.checked(table("code,name", "SOUTH,South"), "regions")

    assert imports.commit(first).status_code == 202
    assert error_code(imports.commit(second)) == (409, "IMPORT_IN_PROGRESS")
    assert imports.commit(regions).status_code == 202

    imports.work()
    assert imports.commit(second).status_code == 202


# --- Workers that die, wait, or come twice ------------------------------------------------


class _PowerCut(BaseException):
    """Not an error that any code could handle."""


def test_a_worker_that_dies_in_the_middle_is_continued(
    imports: Imports, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(background, "BATCH", 2)
    content = table("code,name", *(f"R-{number},Skill {number}" for number in range(7)))
    import_id = imports.checked(content)
    imports.commit(import_id)
    envelope = imports.envelope(import_id, APPLY_EVENT)
    calls = []

    def dies_at_the_fourth(*args: Any) -> Any:
        calls.append(args)
        if len(calls) == 4:
            raise _PowerCut
        return read_row(*args)

    monkeypatch.setattr(background, "read_row", dies_at_the_fourth)
    with pytest.raises(_PowerCut):
        commit_import(imports.services, envelope)
    assert len(imports.audit("skill.created")) == 3

    # The queue delivers the message again while the claim of the dead worker still counts.
    commit_import(imports.services, envelope)
    assert len(imports.audit("skill.created")) == 3
    imports.later()
    imports.work()

    assert imports.shown(import_id)["status"] == "completed"
    assert len(imports.audit("skill.created")) == 7
    assert imports.counts(import_id, "applied") == {"applied": 7}


def test_a_message_that_comes_twice_does_nothing_twice(imports: Imports) -> None:
    import_id = imports.applied(SKILLS)
    version = imports.job(import_id).version

    commit_import(imports.services, imports.envelope(import_id, APPLY_EVENT))

    assert imports.job(import_id).version == version
    assert len(imports.audit("skill.created")) == 3


def test_a_long_import_is_done_by_several_tasks(
    imports: Imports, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(background, "BATCH", 1)
    monkeypatch.setattr(background, "MAX_RUN", timedelta(0))
    import_id = imports.upload(SKILLS)
    for _ in range(5):
        imports.work()
    assert imports.counts(import_id, "create") == {"create": 3}

    imports.commit(import_id)
    for _ in range(5):
        imports.work()

    assert imports.shown(import_id)["status"] == "completed"
    assert len(imports.audit("skill.created")) == 3


def test_an_import_that_never_gets_on_is_given_up(imports: Imports) -> None:
    import_id = imports.upload(SKILLS)
    imports.change(import_id, attempts=MAX_ATTEMPTS)
    imports.work()

    shown = imports.shown(import_id)
    assert (shown["status"], shown["problem"]) == ("failed", "gave_up")
    assert shown["allowed_actions"] == []


def test_a_lost_file_fails_the_import(imports: Imports) -> None:
    import_id = imports.upload(SKILLS)
    imports.services.storage.delete(imports.job(import_id).storage_key)
    imports.work()

    assert imports.shown(import_id)["problem"] == "file_missing"


def test_a_bug_in_one_row_does_not_stop_the_others(
    imports: Imports, monkeypatch: pytest.MonkeyPatch
) -> None:
    import_id = imports.checked(SKILLS)
    imports.commit(import_id)

    def breaks(kind: ImportType, cells: Any) -> Any:
        if cells["code"] == "S-2":
            raise RuntimeError("secret detail")
        return read_row(kind, cells)

    monkeypatch.setattr(background, "read_row", breaks)
    imports.work()

    assert imports.problems(import_id) == [(3, "UNEXPECTED", None)]
    assert "secret" not in str(imports.rows(import_id))
    assert imports.counts(import_id, "applied") == {"applied": 2}


# --- Regular jobs -------------------------------------------------------------------------


def test_a_checked_import_expires(imports: Imports) -> None:
    import_id = imports.checked(SKILLS)
    imports.change(import_id, expires_at=datetime.now(UTC) - timedelta(seconds=1))

    # The screen says it before the regular job has run.
    assert imports.shown(import_id)["status"] == "expired"
    assert error_code(imports.commit(import_id)) == (409, "IMPORT_NOT_VALIDATED")
    expire_imports(imports.services)
    job = imports.job(import_id)
    assert job.status is ImportStatus.EXPIRED
    expire_imports(imports.services)
    assert imports.job(import_id).version == job.version


def test_old_imports_lose_their_file_and_rows_but_keep_their_counts(imports: Imports) -> None:
    old, recent = imports.applied(SKILLS), imports.applied(table("code,name", "S-9,Belts"))
    days = imports.services.import_retention_days
    imports.change(old, ended_at=datetime.now(UTC) - timedelta(days=days))
    storage = imports.services.storage
    storage.read(imports.job(old).storage_key)

    purge_import_data(imports.services)
    purge_import_data(imports.services)

    with pytest.raises(FileMissingError):
        storage.read(imports.job(old).storage_key)
    assert imports.shown(old)["has_rows"] is False
    assert imports.rows(old) == []
    assert imports.counts(old, "applied") == {"applied": 3}
    assert len(imports.rows(recent)) == 1
    assert len(imports.audit("import.purged")) == 1
    assert imports.skill("S-1") is not None


def test_a_forgotten_import_is_asked_for_again(imports: Imports) -> None:
    import_id = imports.upload(SKILLS)
    long_ago = datetime.now(UTC) - timedelta(hours=1)
    with imports.session_factory.begin() as session:
        # The message was handed over, and then the queue lost it.
        session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.aggregate_id == UUID(import_id))
            .values(status="dispatched", dispatched_at=long_ago)
        )
    imports.change(import_id, updated_at=long_ago)

    resume_imports(imports.services)
    resume_imports(imports.services)

    with imports.session_factory() as session:
        events = session.scalars(
            select(OutboxEvent.event_type).where(
                OutboxEvent.aggregate_type == IMPORT, OutboxEvent.aggregate_id == UUID(import_id)
            )
        ).all()
    assert events == [CHECK_EVENT, CHECK_EVENT]
    imports.work()
    assert imports.shown(import_id)["status"] == "validated"


# --- What is refused ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"\xff\xfe\x00c", "encoding"),
        (table("code;name", "S-1;Pumps"), "delimiter"),
        (table("code,name,organization_id", f"S-1,Pumps,{uuid4()}"), "header"),
        (table("code"), "header"),
        (table("code,name"), "empty"),
        (b'code,name\nS-1,"Pumps\n', "format"),
        (table("code,name", *(f"S-{number},x" for number in range(5001))), "too_many_rows"),
    ],
)
def test_a_wrong_file_is_refused_at_once(imports: Imports, content: bytes, reason: str) -> None:
    before = imports.number_of(ImportJob)
    response = imports.send(content)

    assert error_code(response) == (422, "IMPORT_FILE_INVALID")
    assert response.json()["error"]["details"]["reason"] == reason
    assert imports.number_of(ImportJob) == before


def test_the_type_size_and_fields_of_an_upload_are_checked(imports: Imports) -> None:
    assert error_code(imports.send(SKILLS, name="skills.xlsx")) == (415, "UNSUPPORTED_MEDIA_TYPE")
    image = imports.send(SKILLS, content_type="image/png")
    assert error_code(image) == (415, "UNSUPPORTED_MEDIA_TYPE")
    large = b"code,name\n" + b"x" * (5 * 1024 * 1024)
    assert error_code(imports.send(large)) == (413, "PAYLOAD_TOO_LARGE")
    huge = imports.send(large + b"x" * 200_000)
    assert error_code(huge) == (413, "PAYLOAD_TOO_LARGE")
    with_organization = imports.send(SKILLS, organization_id=str(uuid4()))
    assert error_code(with_organization) == (400, "INVALID_REQUEST")
    assert imports.send(SKILLS, "people").status_code == 422
    assert imports.send(SKILLS, headers={}).status_code == 422


def test_the_name_of_a_file_is_never_a_path(imports: Imports) -> None:
    response = imports.send(SKILLS, name="..\\..\\secret/..\\my skills.csv")

    import_id = response.json()["import_id"]
    assert imports.shown(import_id)["file_name"] == "my skills.csv"
    organization = imports.world.organization_id
    assert imports.job(import_id).storage_key.startswith(f"imports/{organization}/")


def test_a_repeated_upload_is_the_same_import(imports: Imports) -> None:
    headers = {"Idempotency-Key": key()}
    first = imports.send(SKILLS, headers=headers).json()
    folder = imports.services.storage
    files = _files(folder, imports.world)

    assert imports.send(SKILLS, headers=headers).json() == first
    other = imports.send(table("code,name", "S-9,Belts"), headers=headers)
    assert error_code(other) == (409, "IDEMPOTENCY_KEY_REUSED")
    # A refused or repeated upload leaves no file behind.
    assert _files(folder, imports.world) == files == 1


def _files(storage: Any, world: World) -> int:
    return len(list((storage._folder / "imports" / str(world.organization_id)).iterdir()))


def test_repeated_decisions_count_once(imports: Imports) -> None:
    import_id = imports.checked(SKILLS)
    version = imports.shown(import_id)["version"]
    one_key = key()

    assert error_code(imports.commit(import_id, version=version + 1)) == (409, "STALE_VERSION")
    assert imports.commit(import_id, version=version, key=one_key).status_code == 202
    assert imports.commit(import_id, version=version, key=one_key).status_code == 202
    assert len(imports.audit("import.confirmed")) == 1
    assert imports.commit(import_id, headers={}).status_code == 422
    assert imports.cancel(import_id, headers={}).status_code == 422


def test_there_is_a_limit_for_each_organization(imports: Imports) -> None:
    imports.http.app.state.settings = imports.http.app.state.settings.model_copy(
        # The world of the test has one already.
        update={"imports_per_hour": imports.number_of(ImportJob) + 2}
    )
    repeated = {"Idempotency-Key": key()}
    assert imports.send(SKILLS, headers=repeated).status_code == 201
    assert imports.send(SKILLS).status_code == 201

    refused = imports.send(SKILLS)
    assert error_code(refused) == (429, "RATE_LIMITED")
    assert refused.json()["error"]["details"]["remaining"] == 0
    assert imports.send(SKILLS, headers=repeated).status_code == 201


def _requests(import_id: str) -> Sequence[tuple[str, dict[str, Any] | None]]:
    return (
        (f"{PATH}/{import_id}", None),
        (f"{PATH}/{import_id}/rows", None),
        (f"{PATH}/{import_id}/errors.csv", None),
        (f"{PATH}/{import_id}/commit", {"expected_version": 1}),
        (f"{PATH}/{import_id}/cancel", {}),
    )


@pytest.mark.parametrize("role", [Role.TECHNICIAN, Role.CUSTOMER])
def test_only_admins_can_import(imports: Imports, role: Role) -> None:
    import_id = imports.checked(SKILLS)
    assert error_code(imports.send(SKILLS, role=role)) == (403, "PERMISSION_DENIED")
    others = [(PATH, None), (f"{PATH}/templates/skills", None)]
    for path, body in [*_requests(import_id), *others]:
        assert error_code(imports.http(role, path, body)) == (403, "PERMISSION_DENIED"), path


def test_another_organization_finds_nothing(imports: Imports, org_b: World) -> None:
    import_id = imports.checked(table("code,name,active", "S-1,Pumps,maybe", "S-2,Valves,"))
    stranger = Http(imports.http.app, org_b)

    for path, body in _requests(import_id):
        assert error_code(stranger(ADMIN, path, body)) == (404, "NOT_FOUND"), path
    listed = stranger(ADMIN, PATH).json()["items"]
    assert import_id not in {one["id"] for one in listed}
    assert imports.shown(import_id)["status"] == "validated"


def test_the_list_is_paged_and_shows_the_newest_first(imports: Imports) -> None:
    first, second = imports.upload(SKILLS), imports.upload(SKILLS)
    regions = imports.upload(table("code,name", "SOUTH,South"), "regions")

    page = imports.http(ADMIN, f"{PATH}?limit=2").json()
    assert [one["id"] for one in page["items"]] == [regions, second]
    rest = imports.http(ADMIN, f"{PATH}?limit=2&cursor={page['next_cursor']}").json()
    assert rest["items"][0]["id"] == first
    only = imports.http(ADMIN, f"{PATH}?type=regions").json()["items"]
    assert [one["id"] for one in only] == [regions]


# --- Size ---------------------------------------------------------------------------------


def _timed(work: Callable[[], None]) -> float:
    start = time.monotonic()
    work()
    return time.monotonic() - start


def test_5000_rows(imports: Imports) -> None:
    """The largest file, of the type with the most columns that point to something."""
    files = everything(uuid4().hex[:8])
    for kind in ("skills", "regions", "asset_types", "customers"):
        imports.applied(files[kind], kind)
    content = table(
        "asset_ref,account_ref,asset_type,region,serial_number",
        *(f"L-{number},K-{number % 2 + 1},COLD,SOUTH,SN-{number}" for number in range(5000)),
    )
    before = imports.number_of(Asset)
    import_id = imports.upload(content, "assets")

    checking = _timed(imports.work)
    assert imports.counts(import_id, "create", "error") == {"create": 5000, "error": 0}
    imports.commit(import_id)
    applying = _timed(imports.work)
    print(f"5,000 rows: checked in {checking:.0f} s, applied in {applying:.0f} s")

    assert imports.shown(import_id)["status"] == "completed"
    assert imports.number_of(Asset) == before + 5000
    with imports.session_factory() as session:
        applied = session.scalar(
            select(func.count()).where(
                ImportRowRecord.import_job_id == UUID(import_id),
                ImportRowRecord.applied_at.is_not(None),
            )
        )
    assert applied == 5000
