"""When the version before still works with the new database (ADR 0016), and what the script and its
files promise each other. With a real server: ``tests/server/test_release.py``."""

import json
import re
import subprocess
import sys
from collections.abc import Iterable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import redis
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.application.background_state import Facts
from app.commands import release
from app.commands.facts import NOT_KNOWN, facts
from app.commands.release import NEVER, NO, YES, drain, judge, silent
from app.config import BACKEND
from app.workers.jobs import Queue

ROOT = BACKEND.parent
SCRIPT = (ROOT / "infra" / "server" / "fieldops").read_text(encoding="utf-8")


def _app(*migrations: tuple[str, str | None], **other: object) -> dict[str, Any]:
    found = [{"revision": revision, "oldest_app": oldest} for revision, oldest in migrations]
    same = {"workflow": "lifecycle-1", "checkpoints": {"tables": 10}, "messages": [2, 1]}
    return {"migrations": found, **same, **other}


OLD = _app(("0044", None), ("0045", None))


@pytest.mark.parametrize(
    ("newer", "code", "comes"),
    [
        # Nothing new in the database.
        (_app(("0044", None), ("0045", None)), YES, ()),
        # Each says that the app of 0045 works with it, or an even older one.
        (_app(("0045", None), ("0046", "0045"), ("0047", "0045")), YES, ("0046", "0047")),
        (_app(("0044", None), ("0045", None), ("0046", "0044")), YES, ("0046",)),
        # The second one needs the app that came with the first one.
        (_app(("0045", None), ("0046", "0045"), ("0047", "0046")), NO, ("0046", "0047")),
        # It says nothing, or something that nobody knows.
        (_app(("0045", None), ("0046", None)), NO, ("0046",)),
        (_app(("0045", None), ("0046", "9999")), NO, ("0046",)),
        # Not the same app.
        (_app(("0044", None)), NEVER, ()),
        (_app(), NEVER, ()),
        ({}, NEVER, ()),
        ({"migrations": NOT_KNOWN}, NEVER, ()),
    ],
)
def test_the_old_app_works_only_when_every_migration_says_so(
    newer: dict[str, Any], code: int, comes: tuple[str, ...]
) -> None:
    found = judge(OLD, newer)
    assert (found.code, found.comes) == (code, comes)
    assert bool(found.reasons) == (code != YES)


@pytest.mark.parametrize("name", ["workflow", "checkpoints", "messages"])
@pytest.mark.parametrize("other", ["another", NOT_KNOWN, None])
def test_the_workflow_and_the_messages_must_be_the_same(name: str, other: object) -> None:
    assert judge(OLD, {**OLD, name: other}).code == NO
    # Also when both do not know it: that is no yes.
    assert judge({**OLD, name: NOT_KNOWN}, {**OLD, name: NOT_KNOWN}).code == NO
    # When no program of it has ever run, only the database counts.
    assert judge(OLD, {**OLD, name: other}, only_database=True).code == YES


def test_a_release_that_broke_off_is_judged_by_what_was_done() -> None:
    newer = _app(("0045", None), ("0046", "0045"), ("0047", None))
    assert judge(OLD, newer).code == NO
    assert judge(OLD, newer, at="0046").code == YES
    assert judge(OLD, newer, at="0045").comes == ()
    # The database is from another version, that the new one does not know.
    assert judge(OLD, newer, knows="0099").code == NEVER
    assert judge(OLD, newer, knows="0046").code == NO


def test_the_facts_need_no_settings_and_come_over_the_standard_input(tmp_path: Path) -> None:
    """As in an older image, which does not have the file."""
    done = subprocess.run(
        [sys.executable, "-"],
        input=(BACKEND / "app" / "commands" / "facts.py").read_text(encoding="utf-8"),
        env={"PATH": "", "HOME": str(tmp_path)},
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "\n" not in done.stdout.strip()  # One line for each version.
    found = json.loads(done.stdout)
    assert found == facts()
    assert NOT_KNOWN not in found.values()
    names = sorted(one.name[:4] for one in (BACKEND / "migrations/versions").glob("[0-9]*.py"))
    assert [one["revision"] for one in found["migrations"]] == names


def test_every_new_migration_says_which_app_works_with_it() -> None:
    """Doc 03 §13. Without it there is no way back, and it should be so on purpose."""
    script = ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini")))
    order = [one.revision for one in reversed(list(script.walk_revisions()))]
    for one in script.walk_revisions():
        if one.revision <= "0045":
            continue
        assert hasattr(one.module, "oldest_app"), f"{one.revision} has no oldest_app"
        oldest = one.module.oldest_app
        assert oldest is None or order.index(oldest) < order.index(one.revision), one.revision


# --- The other questions --------------------------------------------------------------------------


class _Redis:
    """What is in the queues and with the workers, at each look."""

    def __init__(self, looks: Iterable[tuple[dict[str, int], set[str]]]) -> None:
        self.looks = list(looks)

    def llen(self, name: str) -> int:
        return self.looks[0][0].get(name, 0)

    def hkeys(self, name: str) -> list[str]:
        assert name == release.TAKEN
        return list(self.looks[0][1])

    def next(self, _: float) -> None:
        if len(self.looks) > 1:
            del self.looks[0]


def _drained(*looks: tuple[dict[str, int], set[str]]) -> bool:
    client, now = _Redis(looks), [0.0]

    def wait(seconds: float) -> None:
        now[0] += seconds
        client.next(seconds)

    asked: redis.Redis = client  # type: ignore[assignment]
    return drain(asked, seconds=5, clock=lambda: now[0], wait=wait)


def test_the_old_messages_are_done_before_the_old_workers_come_back() -> None:
    queue = Queue.WORKFLOW.value
    assert _drained(({}, set()))
    assert _drained(({queue: 2}, set()), ({queue: 1}, {"a"}), ({}, {"a", "b"}), ({}, set()))
    # Somebody goes on working. What came later does not matter.
    assert _drained(({queue: 1}, {"a"}), ({}, {"b"}), ({queue: 1}, {"b"}), ({queue: 3}, {"c"}))
    # One was only just taken, and is in neither list for a moment.
    assert not _drained(({}, set()), ({}, {"a"}))
    assert not _drained(({queue: 1}, set()))


def test_whoever_was_not_seen_since_the_change_is_named() -> None:
    def ago(seconds: int) -> timedelta:
        return timedelta(seconds=seconds)

    good = Facts(api=ago(5), dispatcher=ago(5), beat=ago(50), queues={"workflow": ago(40)})
    assert silent(good, ago(60)) == []
    assert silent(good, ago(45)) == ["beat"]
    assert silent(Facts(), ago(60)) == ["API", "dispatcher", "beat"]


# --- The script -----------------------------------------------------------------------------------


def test_the_script_uses_words_that_the_app_has() -> None:
    used = set(re.findall(r"app\.commands\.release (\w+)", SCRIPT)) | set(
        re.findall(r"\btool (\w+)", SCRIPT)
    )
    assert used == {"judge", "drain", "alive", "ask"}


def test_every_command_in_a_guide_is_there() -> None:
    commands = set(re.findall(r"^    (?:([a-z-]+) \| )?([a-z-]+)\)", SCRIPT, re.M))
    known = {word for pair in commands for word in pair if word}
    for guide in [*(ROOT / "guides").glob("*.md"), ROOT / "README.md"]:
        for word in re.findall(r"sudo fieldops ([a-z-]+)", guide.read_text(encoding="utf-8")):
            assert word in known, f"{guide.name}: fieldops {word}"
    listed = SCRIPT.partition("<<'HELP'")[2].partition("\nHELP")[0]
    for word in re.findall(r"^fieldops ([a-z]+)(?: \| ([a-z]+))?", listed, re.M):
        assert set(filter(None, word)) <= known


def test_the_last_line_protects_the_script() -> None:
    """A release replaces it while it runs. Bash would go on in the middle of the new one."""
    assert SCRIPT.endswith('\nmain "$@"; exit\n')
