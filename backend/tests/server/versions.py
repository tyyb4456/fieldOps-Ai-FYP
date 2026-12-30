"""A repository with versions of the app, for the tests of a release: the version that was there
before, this one, and some that are made up.

It is a copy, so nothing here touches the repository of the developer. What is not committed yet is
in "this one" too.
"""

import os
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from app.config import BACKEND

HERE = BACKEND.parent
MIGRATIONS = "backend/migrations/versions"
# What a test does to a file: a piece of it, and what comes there instead.
Change = tuple[str, str]


def git(folder: Path, *words: str) -> str:
    return subprocess.run(  # noqa: S603
        [
            # In CI this runs as root, and the files belong to somebody else.
            *("git", "-c", "safe.directory=*", "-c", "user.name=Test", "-c", "user.email=t@test"),
            *("-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-c", "core.hooksPath="),
            *("-c", "advice.detachedHead=false", "-C", str(folder), *words),
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def the_version_before() -> str:
    """The newest release, or without one what was on ``main`` before this work."""
    if given := os.environ.get("FIELDOPS_OLD"):
        return given
    here = git(HERE, "rev-parse", "HEAD")
    for tag in git(HERE, "tag", "--merged", "HEAD", "--sort=-creatordate", "v*").splitlines():
        if git(HERE, "rev-parse", f"{tag}^{{commit}}") != here:
            return tag
    main = git(HERE, "merge-base", "HEAD", "origin/main")
    is_new_work = main != here or git(HERE, "status", "--porcelain")
    return main if is_new_work else git(HERE, "rev-parse", "HEAD^1")


@dataclass(frozen=True)
class Versions:
    """``origin`` is what GitHub is for a server."""

    origin: Path

    @classmethod
    def build(cls, folder: Path) -> "Versions":
        origin = folder / "origin"
        git(HERE, "clone", "--quiet", "--no-hardlinks", str(HERE), str(origin))
        # Tags of the real repository would only be in the way.
        for tag in git(origin, "tag").splitlines():
            git(origin, "tag", "-d", tag)
        # It is in the history of this version, so the copy has it.
        git(origin, "tag", "v1.0.0", git(HERE, "rev-parse", f"{the_version_before()}^{{commit}}"))
        versions = cls(origin)
        git(origin, "checkout", "--quiet", "--detach", "v1.0.0")
        git(origin, "rm", "--quiet", "-r", ".")
        files = git(HERE, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        for name in filter(None, files.split("\0")):
            source, target = HERE / name, origin / name
            if source.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(source, target)
        versions._save("v1.1.0")
        return versions

    def _save(self, tag: str) -> None:
        git(self.origin, "add", "--all")
        git(self.origin, "commit", "--quiet", "--allow-empty", "-m", tag)
        git(self.origin, "tag", tag)

    def make(
        self,
        tag: str,
        *,
        after: str,
        changes: Mapping[str, Change] | None = None,
        migrations: Mapping[str, str] | None = None,
        oldest_app: str = "0045",
    ) -> None:
        """``migrations``: by their number, what they do. ``oldest_app``: "None" for none."""
        git(self.origin, "checkout", "--quiet", "--detach", after)
        for name, (old, new) in (changes or {}).items():
            path = self.origin / name
            text = path.read_text(encoding="utf-8")
            assert text.count(old) == 1, (name, old)
            path.write_text(text.replace(old, new), encoding="utf-8")
        for number, step in (migrations or {}).items():
            folder = self.origin / MIGRATIONS
            before = max(one.name[:4] for one in folder.glob("[0-9]*.py") if one.name[:4] < number)
            oldest = oldest_app if oldest_app == "None" else f'"{oldest_app}"'
            (folder / f"{number}_made_up.py").write_text(
                f'"""Made up for a test."""\n\nfrom alembic import op\n\nrevision = "{number}"\n'
                f'down_revision = "{before}"\nbranch_labels = None\ndepends_on = None\n'
                f"oldest_app = {oldest}\n\n\ndef upgrade() -> None:\n    op.execute({step!r})\n"
                "\n\ndef downgrade() -> None:\n    pass\n",
                encoding="utf-8",
            )
        self._save(tag)

    def newest_migration(self, tag: str) -> str:
        names = git(self.origin, "ls-tree", "--name-only", f"{tag}:{MIGRATIONS}").splitlines()
        return max(name[:4] for name in names if name[0].isdigit())
