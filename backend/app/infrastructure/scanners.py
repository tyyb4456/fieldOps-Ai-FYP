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
from datetime import timedelta
from pathlib import Path

from app.application.scanning import ScanFailedError, ScanProblem, VirusFoundError, VirusScanner
from app.config import MalwareScanner, Settings
from app.infrastructure.clamav import ClamAvScanner

logger = logging.getLogger(__name__)

SCAN_SECONDS = 240

# A file with these words is a virus for the fake scanner.
FAKE_VIRUS = b"FIELDOPS-TEST-VIRUS"

_NOTHING_FOUND = re.compile(r"\bfound no threats\b")
_FOUND = re.compile(r"\bfound [1-9]\d* threats?\b")


class NoScanner:
    """For a server where nobody has set one up."""

    def scan(self, path: Path) -> None:
        raise ScanFailedError(ScanProblem.SCANNER_UNAVAILABLE)


class FakeScanner:
    """For tests, and for trying the app with made-up files. Staging and production refuse it."""

    def scan(self, path: Path) -> None:
        if FAKE_VIRUS in path.read_bytes():
            raise VirusFoundError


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
            raise ScanFailedError(ScanProblem.SCANNER_UNAVAILABLE)
        # Without remediation it only reports, also about folders that are left out otherwise.
        command = [
            str(program), "-Scan", "-ScanType", "3", "-File", str(path), "-DisableRemediation"
        ]  # fmt: skip
        try:
            code, text = self._run(command)
        except subprocess.TimeoutExpired:
            raise ScanFailedError(ScanProblem.SCAN_FAILED) from None
        except OSError as error:
            logger.warning("the virus scanner did not start", extra={"error": type(error).__name__})
            raise ScanFailedError(ScanProblem.SCANNER_UNAVAILABLE) from None
        if _FOUND.search(text):
            raise VirusFoundError
        if code != 0 or not _NOTHING_FOUND.search(text):
            logger.warning("the virus scan did not work", extra={"exit_code": code})
            raise ScanFailedError(ScanProblem.SCAN_FAILED)


def signature_age(scanner: VirusScanner) -> timedelta | None:
    """None: it does not answer, or it is one that does not say. Never raises."""
    if not isinstance(scanner, ClamAvScanner):
        return None
    try:
        return scanner.signature_age()
    except ScanFailedError:
        return None


def build_scanner(settings: Settings) -> VirusScanner:
    match settings.malware_scanner:
        case MalwareScanner.OFF:
            return NoScanner()
        case MalwareScanner.DEFENDER:
            return DefenderScanner()
        case MalwareScanner.CLAMAV:
            return ClamAvScanner(
                settings.clamav_host,
                settings.clamav_port,
                max_signature_days=settings.clamav_max_signature_days,
                seconds=SCAN_SECONDS,
            )
        case MalwareScanner.FAKE:
            return FakeScanner()
