"""The virus scan of a file from a stranger (Doc 11 §9). The API never does it: only a worker."""

from enum import StrEnum
from pathlib import Path
from typing import Protocol


class ScanProblem(StrEnum):
    SCANNER_UNAVAILABLE = "scanner_unavailable"
    SCAN_FAILED = "scan_failed"


class VirusFoundError(Exception):
    """The scanner has said so."""


class ScanFailedError(Exception):
    """The scan did not work, so nobody knows whether the file is good."""

    def __init__(self, problem: ScanProblem) -> None:
        super().__init__(problem.value)
        self.problem = problem


class VirusScanner(Protocol):
    def scan(self, path: Path) -> None:
        """Returns only when the scanner has said that nothing was found.

        Raises ``VirusFoundError``, or ``ScanFailedError`` for anything that is not a clear
        answer. So a file never passes because there is no scanner.
        """
        ...
