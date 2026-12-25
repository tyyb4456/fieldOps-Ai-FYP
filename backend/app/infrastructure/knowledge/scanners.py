"""Virus scanners behind one small interface (ADR 0014, decision 13).

A file passes only when a scanner has clearly said that it found nothing. No scanner, a scan that
broke off, or an answer that nobody understands is never a yes.
"""

import logging
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from app.application.knowledge.checks import CheckFailedError, FileRefusedError, VirusScanner
from app.config import MalwareScanner
from app.domain.knowledge.documents import JobProblem, Refusal

logger = logging.getLogger(__name__)

SCAN_SECONDS = 240

# A file with these words is a virus for the fake scanner.
FAKE_VIRUS = b"FIELDOPS-TEST-VIRUS"

_NOTHING_FOUND = re.compile(r"\bfound no threats\b")
_FOUND = re.compile(r"\bfound [1-9]\d* threats?\b")


class NoScanner:
    """For a server where nobody has set one up."""

    def scan(self, path: Path) -> None:
        raise CheckFailedError(JobProblem.SCANNER_UNAVAILABLE)


class FakeScanner:
    """For tests, and for trying the app with made-up files. Staging and production refuse it."""

    def scan(self, path: Path) -> None:
        if FAKE_VIRUS in path.read_bytes():
            raise FileRefusedError(Refusal.VIRUS)


def _find_defender() -> Path | None:
    """The newest one is in the folder of its version, if there is one:
    https://learn.microsoft.com/en-us/defender-endpoint/command-line-arguments-microsoft-defender-antivirus
    """
    if sys.platform != "win32":
        return None
    data = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    found = data.glob("Microsoft/Windows Defender/Platform/*/MpCmdRun.exe")
    versions = [path for path in found if re.fullmatch(r"[\d.-]+", path.parent.name)]
    if versions:
        return max(
            versions, key=lambda path: [int(x) for x in re.findall(r"\d+", str(path.parent.name))]
        )
    fallback = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
    program = fallback / "Windows Defender" / "MpCmdRun.exe"
    return program if program.exists() else None


Run = Callable[[Sequence[str]], tuple[int, str]]


def _run(command: Sequence[str]) -> tuple[int, str]:
    done = subprocess.run(  # noqa: S603 - a program of Windows, and no shell
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=SCAN_SECONDS,
        check=False,
    )
    return done.returncode, done.stdout.decode("utf-8", errors="replace")


class DefenderScanner:
    """Windows Defender of this computer, for development.

    Its exit code 2 means "found something" and also "did not work", so the text decides too.
    """

    def __init__(
        self, *, find: Callable[[], Path | None] = _find_defender, run: Run = _run
    ) -> None:
        self._find = find
        self._run = run

    def scan(self, path: Path) -> None:
        program = self._find()
        if program is None:
            raise CheckFailedError(JobProblem.SCANNER_UNAVAILABLE)
        # Without remediation it only reports, also about folders that are left out otherwise.
        command = [
            str(program), "-Scan", "-ScanType", "3", "-File", str(path), "-DisableRemediation"
        ]  # fmt: skip
        try:
            code, text = self._run(command)
        except subprocess.TimeoutExpired:
            raise CheckFailedError(JobProblem.SCAN_FAILED) from None
        except OSError as error:
            logger.warning("the virus scanner did not start", extra={"error": type(error).__name__})
            raise CheckFailedError(JobProblem.SCANNER_UNAVAILABLE) from None
        if _FOUND.search(text):
            raise FileRefusedError(Refusal.VIRUS)
        if code != 0 or not _NOTHING_FOUND.search(text):
            logger.warning("the virus scan did not work", extra={"exit_code": code})
            raise CheckFailedError(JobProblem.SCAN_FAILED)


def build_scanner(choice: MalwareScanner) -> VirusScanner:
    match choice:
        case MalwareScanner.OFF:
            return NoScanner()
        case MalwareScanner.DEFENDER:
            return DefenderScanner()
        case MalwareScanner.FAKE:
            return FakeScanner()
