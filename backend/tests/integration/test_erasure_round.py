"""A backup, a deletion on request, everything is lost, and the data of this person is gone again
(ADR 0016). Nobody gets an email twice."""

import shutil
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.commands.__main__ import run
from app.infrastructure.backup.written_down import WrittenDown
from tests.integration.servers import (
    Server,
    another_server,
    empty_place,
    everything_is_lost,
    new_server,
    own_redis,
)
from tests.integration.test_erasure import (
    ADMIN,
    CUSTOMER,
    Life,
    _finish_all,
    _name,
    _user,
    erase,
    live,
    ok,
)

pytestmark = pytest.mark.integration


def _command(settings: Any, *arguments: str) -> None:
    assert run(arguments, settings=settings) == 0


def _heard(server: Server) -> list[tuple[str, str]]:
    return sorted((one.to, one.subject) for one in server.post.delivered.values())


def test_after_a_restore_the_data_is_gone_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with own_redis(), new_server(tmp_path) as before:
        _finish_all(before)
        life = Life(before)
        user_id = _name(before, CUSTOMER, "Sara Khan", "+92 300 5550001")
        email, clerk_id = _user(before, CUSTOMER)["email"], before.world.clerk[CUSTOMER]
        _command(before.settings, "backup", "new-key", "--to", str(before.settings.backup_key_file))
        first = live(life)
        # At the moment of the backup this one is still open.
        second = ok(
            before.http(
                CUSTOMER,
                "/complaints",
                {"description": life.by("customer"), "confirm_not_duplicate": True},
            )
        )
        before.work()
        _command(before.settings, "backup")

        # --- The hours that will be lost ---
        version = ok(before.http(CUSTOMER, f"/complaints/{second['complaint_id']}"))["version"]
        ok(
            before.http(
                CUSTOMER,
                f"/complaints/{second['complaint_id']}/cancel",
                {"reason_text": "It works again.", "expected_version": version},
            )
        )
        before.work()
        erase(before, "person", str(user_id), capsys=capsys)
        before.regular_jobs()
        gone = ("Sara", email, "5550001", *life.of("customer"))
        assert life.places(*gone) == {}
        assert before.clerk.deleted == [clerk_id]
        heard = _heard(before)
        assert heard
        everything_is_lost(before)

        with empty_place(before) as settings:
            _command(settings, "restore", "newest", "--empty-redis")
            said = capsys.readouterr().out
            assert "1 deletions that people have asked for were done again" in said
            # An admin has to end this one: people may still work on it.
            assert second["display_reference"] in said
            assert "0 are missing" in said

            with another_server(before, settings) as after:
                # Before any program of the app has started.
                lived = Life(after)
                left = lived.places(*gone)
                waiting = life.typed.keys() & left.keys()
                assert left == {one: {"complaints.description"} for one in waiting}
                assert len(waiting) == 1
                assert after.http(CUSTOMER, "/me").status_code == 403

                after.work()
                with after.working():
                    _command(settings, "restore", "finish", "--wait", "60")
                after.regular_jobs()
                assert _heard(after) == heard
                # The old account is not there any more, and nobody minds.
                assert set(after.clerk.deleted) == {clerk_id}

                # The admin ends it, and the regular job does the rest.
                shown = ok(after.http(ADMIN, f"/complaints/{second['complaint_id']}"))
                cancel = {
                    "reason_code": "admin_decision",
                    "reason_text": "Asked for.",
                    "expected_version": shown["version"],
                }
                path = f"/admin/complaints/{second['complaint_id']}/cancel"
                ok(after.http(ADMIN, path, cancel))
                after.regular_jobs()
                assert lived.places(*gone) == {}
                assert after.sql(
                    "SELECT count(*) FROM erasures WHERE finished_at IS NULL"
                    " OR provider_done_at IS NULL"
                ) == [(0,)]
                assert ok(after.http(ADMIN, f"/complaints/{first}"))["status"] == "cancelled"


def test_a_restore_cannot_be_finished_without_the_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with own_redis(), new_server(tmp_path) as before:
        _finish_all(before)
        user_id = UUID(_user(before, CUSTOMER)["id"])
        settings = before.settings
        assert settings.backup_folder is not None
        _command(settings, "backup", "new-key", "--to", str(settings.backup_key_file))
        _command(settings, "backup")
        erase(before, "person", str(user_id), capsys=capsys)
        before.regular_jobs()
        _command(settings, "backup")
        listed = settings.backup_folder / "erasures"
        assert len(WrittenDown(settings.backup_folder).all()) == 1
        everything_is_lost(before)

        with empty_place(before) as into:
            broken = listed / f"20290101T000000Z-{uuid4()}.json"
            broken.write_text("{", encoding="utf-8")
            assert run(["restore", "newest", "--empty-redis"], settings=into) == 1
            assert "cannot be read" in capsys.readouterr().err
            broken.unlink()

        with empty_place(before) as into:
            shutil.rmtree(into.storage_folder, ignore_errors=True)
            shutil.move(listed, tmp_path / "somewhere")
            _command(into, "restore", "newest", "--empty-redis")
            # The database knows more than the folder.
            assert "Is it the right folder?" in capsys.readouterr().out
            shutil.move(tmp_path / "somewhere", listed)
            more = WrittenDown(settings.backup_folder)
            (known,) = more.all()
            more.add([type(known)(
                id=uuid4(),
                organization_id=known.organization_id,
                kind=known.kind,
                record_id=known.record_id,
                requested_at=known.requested_at,
            )])  # fmt: skip
            assert run(["restore", "finish"], settings=into) == 1
            assert "Do NOT open the app" in capsys.readouterr().err
