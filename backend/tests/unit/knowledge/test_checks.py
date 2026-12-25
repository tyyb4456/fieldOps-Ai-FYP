"""The checks of a file: the virus scanner, and the process that opens a PDF."""

import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from app.application.knowledge.checks import CheckFailedError, FileRefusedError
from app.config import MalwareScanner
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
from app.infrastructure.knowledge.inspector import SubprocessPdfInspector
from app.infrastructure.knowledge.scanners import (
    FAKE_VIRUS,
    DefenderScanner,
    build_scanner,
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


# --- Virus scanner ------------------------------------------------------------------------


def test_without_a_scanner_no_file_passes(save: Callable[[bytes], Path]) -> None:
    with pytest.raises(CheckFailedError) as failed:
        build_scanner(MalwareScanner.OFF).scan(save(pdf()))
    assert failed.value.problem is JobProblem.SCANNER_UNAVAILABLE


def test_the_fake_scanner_knows_one_virus(save: Callable[[bytes], Path]) -> None:
    scanner = build_scanner(MalwareScanner.FAKE)
    scanner.scan(save(pdf()))
    with pytest.raises(FileRefusedError) as refused:
        scanner.scan(save(pdf() + FAKE_VIRUS))
    assert refused.value.refusal is Refusal.VIRUS


def _defender(code: int, text: str, calls: list[Sequence[str]] | None = None) -> DefenderScanner:
    def run(command: Sequence[str]) -> tuple[int, str]:
        if calls is not None:
            calls.append(command)
        return code, text

    return DefenderScanner(find=lambda: Path("MpCmdRun.exe"), run=run)


def test_defender_passes_a_file_only_with_a_clear_answer(tmp_path: Path) -> None:
    calls: list[Sequence[str]] = []
    path = tmp_path / "document.pdf"
    _defender(0, f"Scan finished.\nScanning {path} found no threats.", calls).scan(path)
    ((_, *arguments),) = calls
    assert arguments == ["-Scan", "-ScanType", "3", "-File", str(path), "-DisableRemediation"]


@pytest.mark.parametrize("code", [0, 2])
def test_defender_finds_something(code: int, tmp_path: Path) -> None:
    text = "Scanning C:\\x found 1 threats.\nThreat : Virus:DOS/EICAR_Test_File"
    with pytest.raises(FileRefusedError) as refused:
        _defender(code, text).scan(tmp_path)
    assert refused.value.refusal is Refusal.VIRUS


@pytest.mark.parametrize(
    ("code", "text"),
    [
        (2, "CmdTool: Failed with hr = 0x80070002."),
        (2, "Scanning C:\\x found no threats."),
        (0, ""),
        (0, "Scan finished."),
    ],
)
def test_any_other_answer_of_defender_is_no_yes(code: int, text: str, tmp_path: Path) -> None:
    with pytest.raises(CheckFailedError) as failed:
        _defender(code, text).scan(tmp_path)
    assert failed.value.problem is JobProblem.SCAN_FAILED


@pytest.mark.parametrize(
    ("error", "problem"),
    [
        (subprocess.TimeoutExpired("x", 1), JobProblem.SCAN_FAILED),
        (PermissionError(), JobProblem.SCANNER_UNAVAILABLE),
    ],
)
def test_a_defender_that_does_not_run_is_no_yes(
    error: Exception, problem: JobProblem, tmp_path: Path
) -> None:
    def run(command: Sequence[str]) -> tuple[int, str]:
        raise error

    with pytest.raises(CheckFailedError) as failed:
        DefenderScanner(find=lambda: Path("MpCmdRun.exe"), run=run).scan(tmp_path)
    assert failed.value.problem is problem

    with pytest.raises(CheckFailedError) as missing:
        DefenderScanner(find=lambda: None, run=run).scan(tmp_path)
    assert missing.value.problem is JobProblem.SCANNER_UNAVAILABLE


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


@pytest.mark.skipif(sys.platform != "win32", reason="Linux needs a sandbox for this (ADR 0014)")
def test_on_windows_the_process_cannot_start_another(save: Callable[[bytes], Path]) -> None:
    inspector = SubprocessPdfInspector(program=HOSTILE)
    with pytest.raises(CheckFailedError):
        inspector.inspect(save(b"child"))


def test_the_api_never_loads_the_pdf_library() -> None:
    code = "import sys, app.main, app.workers.jobs; sys.exit('pymupdf' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0  # noqa: S603
