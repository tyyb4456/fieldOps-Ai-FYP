"""The virus scanners behind their interface: only a clear answer lets a file pass."""

import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from app.application.scanning import ScanFailedError, ScanProblem, VirusFoundError, VirusScanner
from app.config import MalwareScanner, Settings
from app.domain.knowledge.documents import JobProblem
from app.infrastructure.scanners import FAKE_VIRUS, DefenderScanner, build_scanner
from tests.pdfs import pdf


@pytest.fixture
def save(tmp_path: Path) -> Callable[[bytes], Path]:
    def write(content: bytes) -> Path:
        path = tmp_path / "document.pdf"
        path.write_bytes(content)
        return path

    return write


def _chosen(choice: MalwareScanner) -> VirusScanner:
    return build_scanner(Settings(malware_scanner=choice, _env_file=None))


def test_the_knowledge_base_knows_every_problem_of_a_scan() -> None:
    for problem in ScanProblem:
        assert JobProblem(problem.value)


def test_without_a_scanner_no_file_passes(save: Callable[[bytes], Path]) -> None:
    with pytest.raises(ScanFailedError) as failed:
        _chosen(MalwareScanner.OFF).scan(save(pdf()))
    assert failed.value.problem is ScanProblem.SCANNER_UNAVAILABLE


def test_the_fake_scanner_knows_one_virus(save: Callable[[bytes], Path]) -> None:
    scanner = _chosen(MalwareScanner.FAKE)
    scanner.scan(save(pdf()))
    with pytest.raises(VirusFoundError):
        scanner.scan(save(pdf() + FAKE_VIRUS))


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
    with pytest.raises(VirusFoundError):
        _defender(code, text).scan(tmp_path)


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
    with pytest.raises(ScanFailedError) as failed:
        _defender(code, text).scan(tmp_path)
    assert failed.value.problem is ScanProblem.SCAN_FAILED


@pytest.mark.parametrize(
    ("error", "problem"),
    [
        (subprocess.TimeoutExpired("x", 1), ScanProblem.SCAN_FAILED),
        (PermissionError(), ScanProblem.SCANNER_UNAVAILABLE),
    ],
)
def test_a_defender_that_does_not_run_is_no_yes(
    error: Exception, problem: ScanProblem, tmp_path: Path
) -> None:
    def run(command: Sequence[str]) -> tuple[int, str]:
        raise error

    with pytest.raises(ScanFailedError) as failed:
        DefenderScanner(find=lambda: Path("MpCmdRun.exe"), run=run).scan(tmp_path)
    assert failed.value.problem is problem

    with pytest.raises(ScanFailedError) as missing:
        DefenderScanner(find=lambda: None, run=run).scan(tmp_path)
    assert missing.value.problem is ScanProblem.SCANNER_UNAVAILABLE
