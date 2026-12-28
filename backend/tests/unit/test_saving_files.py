"""A file is on the disk before anybody can save its row (ADR 0016)."""

import os
import sys
from pathlib import Path
from typing import Any

import pytest

from app.common.exceptions import ServiceUnavailableError
from app.infrastructure.storage.local import LocalFileStorage


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such step for a folder")
def test_a_file_is_on_the_disk_before_it_has_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps: list[str] = []
    sync, replace = os.fsync, os.replace

    def note_sync(opened: int) -> None:
        steps.append("folder" if os.path.isdir(f"/proc/self/fd/{opened}") else "file")
        sync(opened)

    def note_name(*names: Any) -> None:
        steps.append("name")
        replace(*names)

    monkeypatch.setattr(os, "fsync", note_sync)
    monkeypatch.setattr(os, "replace", note_name)
    LocalFileStorage(tmp_path).save("evidence/a.jpg", b"12345")

    assert steps == ["file", "name", "folder"]
    assert (tmp_path / "evidence" / "a.jpg").read_bytes() == b"12345"


def test_a_full_disk_leaves_no_half_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(_: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(ServiceUnavailableError):
        LocalFileStorage(tmp_path).save("evidence/a.jpg", b"12345")
    assert [one for one in tmp_path.rglob("*") if one.is_file()] == []
