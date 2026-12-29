"""One rehearsal from beginning to end, word for word with the guides (Doc 12, Phase 12, task 19).

    REHEARSAL=1 uv run pytest -m server tests/server/test_rehearsal.py -s        about 20 minutes

It runs the commands that stand in the guides, in their order, at their real places: /etc/fieldops,
/opt/fieldops, /srv/fieldops. So it is only for a computer that is thrown away afterwards, and it
stops when something of a server is there already.

Not real are only Clerk and Resend (a stand-in with their names), the certificate, and the address
of the repository, which leads to a copy on this computer. What a guide leaves open, for example the
ID of a backup, is filled in here, and nothing else.
"""

import json
import os
import pty
import re
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from app.config import BACKEND
from tests.integration.test_imports import everything
from tests.server.conftest import looked_after
from tests.server.package import Package, certificates
from tests.server.versions import MIGRATIONS, git

pytestmark = [
    pytest.mark.server,
    pytest.mark.skipif("REHEARSAL" not in os.environ, reason="only on a computer to throw away"),
]
GUIDES = BACKEND.parent / "guides"
GITHUB = "https://github.com/tyyb4456/fieldOps-Ai-FYP.git"
PLACES = ("/etc/fieldops", "/opt/fieldops", "/srv/fieldops", "/srv/incident")
CLERK_KEY = "sk_live_made_up_clerk_secret_key"
SARA = "sara@example.com"


def blocks(guide: str, heading: str, language: str = "bash") -> list[str]:
    """Everything that a reader copies from this part of a guide."""
    text = (GUIDES / guide).read_text(encoding="utf-8")
    level = heading.split(" ", 1)[0]
    found = re.search(
        rf"^{re.escape(heading)}\n(.*?)(?=^#{{1,{len(level)}}} |\Z)", text, re.M | re.S
    )
    assert found is not None, f"{guide} has no part {heading!r}"
    lines = re.findall(rf"^( *)```{language}\n(.*?)^ *```", found[1], re.M | re.S)
    assert lines, f"{guide}, {heading}: nothing to copy"
    return [re.sub(rf"^{indent}", "", block, flags=re.M) for indent, block in lines]


@dataclass
class Real(Package):
    """The same helpers, at the real places and with the real names."""

    name: str = "fieldops"
    program: Path = Path("/usr/local/bin/fieldops")
    version: str | None = None
    usb_stick: dict[str, str] = field(default_factory=dict)

    @property
    def home(self) -> Path:
        return Path("/etc/fieldops")

    @property
    def backups(self) -> Path:
        return Path("/srv/fieldops/backups")

    @property
    def address(self) -> str:
        return "https://localhost"

    @property
    def environment(self) -> dict[str, str]:
        ours = {"FIELDOPS_COMPOSE", "FIELDOPS_LEAST_GB", "FIELDOPS_BUILD_OPTIONS"}
        ours |= {"FIELDOPS_TRIES", "OUTSIDE", "OUTSIDE_PROGRAM", "CLAMAV_NO_FRESHCLAMD"}
        found = {
            name: value
            for name, value in super().environment.items()
            if name in ours or not name.isupper() or name in ("HOME", "LANG", "TERM")
        }
        return {
            **found,
            # This test is root already, and the real "sudo" would forget the stand-ins.
            "PATH": f"{self.folder / 'bin'}:{os.environ['PATH']}",
            "GIT_CONFIG_GLOBAL": str(self.folder / "gitconfig"),
        }

    def copy_and_paste(
        self, block: str, *, typed: str = "", where: str | None = None, code: int = 0, **fill: str
    ) -> str:
        """``typed``: what the person writes when it asks. ``fill``: what the guide leaves open."""
        for old, new in fill.items():
            assert old in block, (old, block)
            block = block.replace(old, new)
        print(f"\n$ {block.strip()}", flush=True)
        # Something that asks looks whether a person is there.
        ours, theirs = pty.openpty()
        os.write(ours, typed.encode())
        try:
            done = subprocess.run(  # noqa: S603
                ["bash", "-e", "-o", "pipefail", "-c", block],  # noqa: S607
                env=self.environment,
                cwd=where or str(self.folder),
                stdin=theirs,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                check=False,
                timeout=1800,
            )
        finally:
            os.close(ours)
            os.close(theirs)
        said = "\n".join(line for line in done.stdout.splitlines() if not line.startswith("#"))
        print(said, flush=True)
        assert done.returncode == code, said
        return said


@pytest.fixture(scope="module")
def real(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Real]:
    folder = Path(tmp_path_factory.mktemp("rehearsal", numbered=True))
    real = Real(folder)
    there = [place for place in (*PLACES, str(real.program)) if os.path.lexists(place)]
    for kind in ("container", "volume"):
        everything_there = ("-a",) if kind == "container" else ()
        there += real.docker(
            *(kind, "ls", *everything_there, "-q"),
            *("--filter", "label=com.docker.compose.project=fieldops"),
        ).split()
    if there:
        pytest.fail(f"This computer has something of a server or a developer: {there}")

    _the_world_outside(real)
    for _ in looked_after(real):
        try:
            yield real
        finally:
            if "KEEP_THE_SERVER" not in os.environ:
                for place in PLACES:
                    shutil.rmtree(place, ignore_errors=True)
                real.program.unlink(missing_ok=True)


def _the_world_outside(real: Real) -> None:
    """GitHub, Clerk, Resend, and the computer of the owner."""
    (real.folder / "bin").mkdir()
    sudo = real.folder / "bin" / "sudo"
    sudo.write_text('#!/bin/sh\nexec "$@"\n')
    sudo.chmod(0o755)
    github, owner = real.folder / "github.git", real.folder / "owner"
    (real.folder / "gitconfig").write_text(
        f'[url "{github}"]\n\tinsteadOf = {GITHUB}\n[safe]\n\tdirectory = *\n'
        "[user]\n\tname = Test\n\temail = test@example.test\n[advice]\n\tdetachedHead = false\n"
    )
    git(real.folder, "init", "--quiet", "--bare", "--initial-branch=main", str(github))
    git(real.folder, "clone", "--quiet", str(github), str(owner))
    here = BACKEND.parent
    for name in git(here, "ls-files", "--cached", "--others", "--exclude-standard").splitlines():
        if (here / name).is_file():
            (owner / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(here / name, owner / name)
    git(owner, "checkout", "--quiet", "-B", "main")
    _merge(owner, "This version")

    certificates(real.outside, "localhost", "clerk.example.test", "api.clerk.com", "api.resend.com")
    (real.outside / "jwks.json").write_text(json.dumps({"keys": [real.key.public_jwk()]}))
    shutil.chown(real.outside, 10001)
    for one in real.outside.iterdir():
        one.chmod(0o644)


def _merge(owner: Path, what: str) -> None:
    git(owner, "add", "--all")
    git(owner, "commit", "--quiet", "-m", what)
    git(owner, "push", "--quiet", "origin", "main")


def _migration(owner: Path, number: str, step: str, oldest_app: str) -> None:
    folder = owner / MIGRATIONS
    before = max(one.name[:4] for one in folder.glob("[0-9]*.py"))
    (folder / f"{number}_made_up.py").write_text(
        f'"""Made up."""\n\nfrom alembic import op\n\nrevision = "{number}"\n'
        f'down_revision = "{before}"\nbranch_labels = None\ndepends_on = None\n'
        f"oldest_app = {oldest_app}\n\n\ndef upgrade() -> None:\n    op.execute({step!r})\n"
    )


def _fill_in_the_settings(real: Real) -> None:
    """Part 2 of the guide, by hand in an editor."""
    real.fill_in(
        DOMAIN="localhost",
        CLERK_ISSUER="https://clerk.example.test",
        CLERK_PUBLISHABLE_KEY="pk_test_bWFkZS11cA",
        CERTIFICATE="files",
        APP_ENV="staging",
        EMBEDDER="off",
        LOG_DRIVER=os.environ.get("FIELDOPS_LOG_DRIVER", "json-file"),
    )
    _put_the_certificate(real)


def _put_the_certificate(real: Real) -> None:
    (real.home / "certificate").mkdir(exist_ok=True)
    for file in ("fullchain.pem", "privkey.pem"):
        shutil.copy(real.outside / file, real.home / "certificate" / file)


# --- The first day ------------------------------------------------------------------------------


def test_1_install(real: Real) -> None:
    guide = "install-a-server.md"
    owner = str(real.folder / "owner")
    (name,) = blocks("release.md", "## Give it a name")
    real.copy_and_paste(name.replace("v1.1.0", "v1.0.0"), where=owner)

    (get,) = blocks(guide, "## 1. Get the app")
    real.copy_and_paste(get)
    (settings,) = blocks(guide, "## 2. The settings")
    said = real.copy_and_paste(settings, code=1)
    assert "Fill in /etc/fieldops/settings.env" in said
    _fill_in_the_settings(real)

    (install,) = blocks(guide, "## 3. Install")
    said = real.copy_and_paste(install, typed=f"{CLERK_KEY}\n")
    assert "IMPORTANT: a new key for the backups" in said
    assert CLERK_KEY not in said
    (copy,) = blocks(guide, "## 4. Keep the key")
    key, settings_file = copy.splitlines()
    real.usb_stick["key"] = real.copy_and_paste(key)
    real.usb_stick["settings"] = real.copy_and_paste(settings_file)
    # What the test has printed is not the file.
    real.usb_stick["key"] = (real.home / "secrets" / "backup_key").read_text()
    real.usb_stick["settings"] = (real.home / "settings.env").read_text()

    (organization,) = blocks(guide, "## 5. The first organization")
    assert "Invitation sent" in real.copy_and_paste(organization)
    (invitation,) = real.told("invitation")
    assert invitation["email_address"] == SARA
    (deletion,) = blocks(guide, "## 6. Switch on the deletion of old data")
    real.copy_and_paste(deletion)
    assert "was restored in a test" in real.copy_and_paste("sudo fieldops backup list")


# --- The first weeks ----------------------------------------------------------------------------


def _wait_for(real: Real, who: Any, path: str, check: Any, what: str) -> Any:
    return real.wait(lambda: check(who.get(path)), what, 90)


def test_2_the_organization_and_its_first_complaint(real: Real) -> None:
    """guides/set-up-your-organization.md: the files in their order, the invitations, and work."""
    sara = real.person(SARA)
    assert sara.get("/me")["roles"] == ["admin"]
    for kind, content in everything("rehearsal").items():
        file = (f"{kind}.csv", content, "text/csv")
        sent = sara.send("/admin/imports", file=file, form={"type": kind})
        path = f"/admin/imports/{sent['import_id']}"
        checked = _wait_for(
            real, sara, path, lambda one: one if one["status"] == "validated" else None, kind
        )
        assert checked["counts"]["error"] == 0, kind
        sara.send(f"{path}/commit", {"expected_version": checked["version"]})
        _wait_for(real, sara, path, lambda one: one["status"] == "completed", kind)
    people = sara.get("/admin/invitations?limit=100")["items"]
    waiting = [one["user_id"] for one in people if one["status"] == "not_invited"]
    sara.send("/admin/invitations", {"user_ids": waiting})
    real.wait(lambda: len(real.told("invitation")) == 1 + len(waiting), "the invitations", 60)

    omar = real.person("omar-rehearsal@example.test")
    lena = real.person("lena-rehearsal@example.test")
    assert omar.get("/me")["roles"] == ["technician"] and lena.get("/me")["roles"] == ["customer"]
    assert sara.get("/admin/setup/status")["ready_for_assignments"] is True

    _whole_way(real, "The cold room is warm.")
    assert real.alerts() == set()


def _report(real: Real, words: str) -> str:
    lena = real.person("lena-rehearsal@example.test")
    asset = next(one for one in lena.get("/me/assets")["items"] if one["reference"] == "M-1")
    body = {"description": words, "asset_id": asset["id"], "confirm_not_duplicate": True}
    return str(lena.send("/complaints", body)["complaint_id"])


def _whole_way(real: Real, words: str, complaint: str | None = None) -> None:
    """From the report, or one that was made before, until the customer says: it is fixed."""
    sara, omar, lena = (
        real.person(email)
        for email in (SARA, "omar-rehearsal@example.test", "lena-rehearsal@example.test")
    )
    path = f"/complaints/{complaint or _report(real, words)}"

    def review(kind: str) -> tuple[str, dict[str, Any]]:
        def mine(one: dict[str, Any]) -> str | None:
            return next((r["review_id"] for r in one["pending_reviews"] if r["type"] == kind), None)

        review_id = _wait_for(real, sara, path, mine, kind)
        return f"/reviews/{review_id}", sara.get(f"/reviews/{review_id}")

    where, found = review("complaint_review")
    sara.send(f"{where}/decision", {"decision": "approve", "expected_version": found["version"]})
    where, found = review("assignment_review")
    (technician,) = found["technicians"]["eligible"]
    body = {"decision": "approve", "technician_id": technician["technician_id"]}
    sara.send(f"{where}/assignment-decision", {**body, "expected_version": found["version"]})
    order = _wait_for(real, sara, path, lambda one: one["work_orders"], "a job")[-1]
    job = f"/work-orders/{order['work_order_id']}"
    ready = _wait_for(
        real, omar, job, lambda one: one if one["status"] == "assigned" else None, "the job"
    )
    omar.send(f"{job}/start", {"expected_version": ready["version"]})
    report = {
        "work_performed": ["Cleaned the line."],
        "observations": ["It is cold again."],
        "parts_used": [],
        "outcome": "fixed",
        "expected_version": omar.get(job)["version"],
    }
    omar.send(f"{job}/completion", report)
    where, found = review("report_review")
    sara.send(f"{where}/decision", {"decision": "approve", "expected_version": found["version"]})
    version = _wait_for(
        real,
        lena,
        path,
        lambda one: one["version"] if one["status"] == "awaiting_customer_confirmation" else None,
        "the question whether it is fixed",
    )
    lena.send(f"{path}/resolution", {"outcome": "fixed", "expected_version": version})
    assert lena.get(path)["status"] == "completed"


# --- New versions -------------------------------------------------------------------------------


def test_3_release_and_back_and_forward(real: Real) -> None:
    owner = real.folder / "owner"
    _migration(owner, "9001", "CREATE TABLE made_up (id int PRIMARY KEY)", '"0045"')
    _merge(owner, "The next one")
    (name,) = blocks("release.md", "## Give it a name")
    real.copy_and_paste(name, where=str(owner))

    (release,) = blocks("release.md", "## Do it")
    said = real.copy_and_paste(release)
    assert "there is a way back" in said and "v1.1.0 runs" in said
    _whole_way(real, "It is loud.")

    begun = _report(real, "It drips.")
    (back,) = blocks("release.md", "## The way back")
    said = real.copy_and_paste(back)
    assert "v1.0.0 runs, with the database of v1.1.0" in said
    assert "-> v1.0.0" in real.copy_and_paste("sudo fieldops versions").replace("  ", " ")
    _whole_way(real, "", begun)

    assert "v1.1.0 runs" in real.copy_and_paste(release)


def test_4_a_version_without_a_way_back_and_the_backup_from_before(real: Real) -> None:
    owner = real.folder / "owner"
    _migration(owner, "9002", "ALTER TABLE made_up RENAME TO made_up_too", "None")
    _merge(owner, "A large one")
    (name,) = blocks("release.md", "## Give it a name")
    real.copy_and_paste(name.replace("v1.1.0", "v2.0.0"), where=str(owner))
    (release,) = blocks("release.md", "## Do it")
    release = release.replace("v1.1.0", "v2.0.0")
    assert "Nothing was changed" in real.copy_and_paste(release, typed="no\n", code=1)
    said = real.copy_and_paste(release, typed="stop the app\n")
    assert "THERE IS NO WAY BACK" in said and "v2.0.0 runs" in said
    _whole_way(real, "It smells.")

    (back,) = blocks("release.md", "## The way back")
    assert "THERE IS NO WAY BACK" in real.copy_and_paste(back, code=1)
    (with_backup,) = blocks("release.md", "## When there is no way back")
    # The new version has made a backup too, as it does every four hours.
    real.copy_and_paste("sudo fieldops backup")
    checkout, restore = with_backup.splitlines()
    real.copy_and_paste(checkout.replace("v1.0.0", "v1.1.0"))
    said = real.copy_and_paste(restore, code=1)
    assert "too new for this version of the app" in said and "Nothing was changed" in said
    fits = re.search(r"or the backup (\S+), which is older", said)
    assert fits is not None
    said = real.copy_and_paste(f"{restore} {fits[1]}", typed="restore\n")
    assert "Everything is back" in said
    assert (real.home / "version").read_text().strip() == "v1.1.0"
    _whole_way(real, "It is warm again.")


# --- Secrets, and a bad day -----------------------------------------------------------------------


def test_5_new_secrets(real: Real) -> None:
    guide = "replace-a-secret.md"
    before = {one: (real.home / "secrets" / one).read_bytes() for one in real.secrets()}
    (theirs,) = blocks(guide, "## Keys of others")
    real.copy_and_paste(theirs, typed="sk_live_another_made_up_key\n")
    (ours,) = blocks(guide, "## Our own passwords")
    real.copy_and_paste(ours)
    new_key, forget = blocks(guide, "## The key of the backups")
    real.copy_and_paste(new_key)
    real.usb_stick["key"] = (real.home / "secrets" / "backup_key").read_text()
    real.copy_and_paste("sudo fieldops backup")
    # One that was made with the old key can still be read.
    ids = re.findall(r"^\d{8}T\S+", real.copy_and_paste("sudo fieldops backup list"), re.M)
    for one in (ids[0], ids[-1]):
        assert "is good" in real.copy_and_paste(f"sudo fieldops backup check {one}")
    assert "that only the old key opens" in real.copy_and_paste(forget, code=1)
    after = {one: (real.home / "secrets" / one).read_bytes() for one in real.secrets()}
    assert {one for one in before if before[one] == after[one]} == {"postgres_password"}
    _whole_way(real, "It blinks.")


def test_6_a_bad_day(real: Real) -> None:
    """What the first 15 minutes keep, and the questions about one person."""
    (keep,) = blocks("incident.md", "## The first 15 minutes")
    real.copy_and_paste(keep)
    assert Path("/srv/incident/logs.json.gz").stat().st_size > 20
    psql = "sudo fieldops psql -At"
    who = blocks("incident.md", "## Find out what has happened", "sql")
    said = real.copy_and_paste(f"{psql} <<'SQL'\n{who[0].replace('sara@example.com', SARA)}SQL")
    sara = said.split("|")[0].strip()
    done = real.copy_and_paste(f"{psql} <<'SQL'\n{who[1].replace('ID', sara)}SQL")
    assert "complaint.approved" in done
    _, asked = blocks("incident.md", "## Find out what has happened")[0].strip().splitlines()
    assert "/api/v1/" in real.copy_and_paste(asked.replace('"ID"', f'"{sara}"'))

    # The app is closed for everybody, and opened again.
    real.copy_and_paste("sudo fieldops compose stop proxy")
    assert not real.answers()
    real.copy_and_paste("sudo fieldops start")
    assert real.answers()


# --- Everything is lost ---------------------------------------------------------------------------


def test_7_the_whole_server_is_lost(real: Real) -> None:
    begun = _report(real, "It is the last one before the fire.")
    real.copy_and_paste("sudo fieldops backup")
    # There is a copy of the backups in another place, and the USB stick. Nothing else.
    copy = real.folder / "another-place"
    shutil.copytree(real.backups, copy)
    real.end()
    for place in PLACES:
        shutil.rmtree(place, ignore_errors=True)
    real.program.unlink()
    for tag in real.docker("image", "ls", "fieldops-app", "--format", "{{.Tag}}").split():
        real.docker("image", "rm", "-f", f"fieldops-app:{tag}", f"fieldops-web:{tag}")

    (get,) = blocks("install-a-server.md", "## 1. Get the app")
    real.copy_and_paste(get.replace("v1.0.0", "v1.1.0"))
    (settings,) = blocks("install-a-server.md", "## 2. The settings")
    real.copy_and_paste(settings, code=1)
    (real.home / "settings.env").write_text(real.usb_stick["settings"])
    _put_the_certificate(real)
    real.backups.parent.mkdir(parents=True)
    shutil.copytree(copy, real.backups)
    stick = real.folder / "key-from-the-stick"
    stick.write_text(real.usb_stick["key"])
    put_back = next(
        one
        for one in blocks("restore-a-backup.md", "## On a server: the short way")
        if "YOUR-COPY-OF-THE-KEY" in one
    )
    real.copy_and_paste(put_back.replace("YOUR-COPY-OF-THE-KEY", str(stick)))
    said = real.copy_and_paste("sudo fieldops restore", typed=f"{CLERK_KEY}\nrestore\n")
    assert "Everything is back" in said

    _whole_way(real, "", begun)
    assert real.number("SELECT count(*) FROM complaints WHERE status = 'completed'") >= 6
    real.wait(lambda: real.alerts() == set(), "the state is good", 180)
    real.copy_and_paste("sudo fieldops state", code=real.code("state")[0])
