"""The checks of a file: the virus scanner, and the process that opens a PDF."""

import os
import socket
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from app.application.knowledge.checks import CheckFailedError, FileRefusedError
from app.domain.knowledge.documents import (
    Equipment,
    JobProblem,
    JobStatus,
    Refusal,
    VersionAction,
    VersionStatus,
    each_once,
    version_actions,
)
from app.infrastructure.knowledge.inspector import (
    PROGRAM,
    READING_PROGRAM,
    SubprocessPdfInspector,
)
from tests.pdfs import pdf

HOSTILE = "tests.unit.knowledge.hostile_pdf_program"
MB = 1024 * 1024


@pytest.fixture
def save(tmp_path: Path) -> Callable[[bytes], Path]:
    def write(content: bytes) -> Path:
        path = tmp_path / "document.pdf"
        path.write_bytes(content)
        return path

    return write


# --- Rules --------------------------------------------------------------------------------


def test_only_a_check_that_did_not_work_can_be_repeated() -> None:
    repeatable = {
        (version, job)
        for version in VersionStatus
        for job in JobStatus
        if VersionAction.CHECK_AGAIN in version_actions(version, job)
    }
    assert repeatable == {(VersionStatus.QUARANTINED, JobStatus.FAILED)}


def test_the_same_equipment_counts_once() -> None:
    first, same, other = (
        Equipment("Acme", "P-1"),
        Equipment("ACME", "p-1"),
        Equipment("Acme", "P-2"),
    )
    assert each_once([first, same, other]) == (first, other)


# --- The process that opens a PDF ---------------------------------------------------------


def test_a_good_pdf_passes(save: Callable[[bytes], Path]) -> None:
    assert SubprocessPdfInspector().inspect(save(pdf(3))) == 3


@pytest.mark.parametrize(
    ("content", "refusal"),
    [
        (pdf(password="u"), Refusal.PASSWORD),
        (pdf(3), Refusal.TOO_MANY_PAGES),
        (pdf(text=""), Refusal.NO_TEXT),
        (b"%PDF-1.7\nnothing more\n%%EOF", Refusal.UNREADABLE),
    ],
    ids=lambda value: value.value if isinstance(value, Refusal) else "",
)
def test_a_bad_pdf_is_refused(
    save: Callable[[bytes], Path], content: bytes, refusal: Refusal
) -> None:
    with pytest.raises(FileRefusedError) as refused:
        SubprocessPdfInspector(max_pages=2).inspect(save(content))
    assert refused.value.refusal is refusal


def test_the_real_program_has_these_limits_too(save: Callable[[bytes], Path]) -> None:
    with pytest.raises(CheckFailedError):
        SubprocessPdfInspector(memory_bytes=8 * MB).inspect(save(pdf()))


@pytest.mark.parametrize(
    ("what", "problem"),
    [
        ("sleep", JobProblem.LIMIT_REACHED),
        ("memory", JobProblem.LIMIT_REACHED),
        ("crash", JobProblem.READING_FAILED),
        ("talk", JobProblem.READING_FAILED),
        ("secret", JobProblem.READING_FAILED),
    ],
)
def test_a_process_that_goes_wrong_is_no_yes(
    save: Callable[[bytes], Path],
    monkeypatch: pytest.MonkeyPatch,
    what: str,
    problem: JobProblem,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    seconds = 3 if what == "sleep" else 60
    inspector = SubprocessPdfInspector(seconds=seconds, memory_bytes=256 * MB, program=HOSTILE)
    with pytest.raises(CheckFailedError) as failed:
        inspector.inspect(save(what.encode()))
    assert failed.value.problem is problem


def test_the_process_cannot_start_another_program(save: Callable[[bytes], Path]) -> None:
    inspector = SubprocessPdfInspector(program=HOSTILE)
    with pytest.raises(CheckFailedError):
        inspector.inspect(save(b"child"))


only_linux = pytest.mark.skipif(
    sys.platform != "linux", reason="only Linux has this block (ADR 0016)"
)


@only_linux
def test_the_process_has_no_network(save: Callable[[bytes], Path]) -> None:
    """Somebody listens here, so without the block it would get through."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        address = f"network {server.getsockname()[1]}"
        inspector = SubprocessPdfInspector(program=HOSTILE)
        # Five ways, and one more for each answer.
        assert inspector.inspect(save(f"open {address}".encode())) == 6
        assert inspector.inspect(save(address.encode())) == 1


@only_linux
@pytest.mark.skipif(
    sys.platform == "linux" and os.geteuid() == 0, reason="root may read every process (ADR 0016)"
)
def test_the_process_cannot_look_into_its_worker(save: Callable[[bytes], Path]) -> None:
    """Neither its settings nor its memory. The answer is one more than what it could open."""
    assert SubprocessPdfInspector(program=HOSTILE).inspect(save(b"worker")) == 1


@only_linux
@pytest.mark.parametrize("what", ["no filter", "other machine", "filter without effect"])
@pytest.mark.parametrize("program", [PROGRAM, READING_PROGRAM])
def test_without_the_block_no_file_is_opened(
    save: Callable[[bytes], Path], what: str, program: str
) -> None:
    """With the real programs: only the call to the system is replaced."""
    path = save(pdf())
    code = f"""
import runpy, sys
from app.infrastructure.knowledge import process_limits as limits

def fail(option, first, second=0):
    if option == limits._PR_SET_SECCOMP:
        raise OSError

if {what!r} == "other machine":
    limits._MACHINES = {{}}
else:
    limits._prctl = fail if {what!r} == "no filter" else lambda *values: None
sys.argv = ["x", {str(path)!r}, "1", str(4 * 1024**3), "60"]
try:
    runpy.run_module({program!r}, run_name="__main__")
except OSError:
    sys.exit(7 if "pymupdf" not in sys.modules else 8)
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, check=False)  # noqa: S603
    assert (done.returncode, done.stdout) == (7, b""), done.stderr
    assert [one.name for one in path.parent.iterdir()] == [path.name]


@only_linux
def test_a_worker_that_cannot_protect_itself_opens_no_file(
    save: Callable[[bytes], Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> None:
        raise OSError

    monkeypatch.setattr("app.infrastructure.knowledge.inspector.hide_this_process", fail)
    with pytest.raises(CheckFailedError):
        SubprocessPdfInspector().inspect(save(pdf()))


def test_the_api_never_loads_the_pdf_library() -> None:
    code = "import sys, app.main, app.workers.jobs; sys.exit('pymupdf' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0  # noqa: S603
