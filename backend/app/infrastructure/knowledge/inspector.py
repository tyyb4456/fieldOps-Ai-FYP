"""Opens a PDF in another process, so that a file can neither stop nor read this one."""

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from app.application.knowledge.checks import CheckFailedError, FileRefusedError
from app.config import BACKEND
from app.domain.knowledge.documents import MAX_PAGES, JobProblem, Refusal

logger = logging.getLogger(__name__)

PROGRAM = "app.infrastructure.knowledge.inspect_pdf"
# The manuals of the evaluation (up to 213 pages and 37 MB) need 2 seconds and less than 64 MB.
SECONDS = 60
MEMORY_BYTES = 512 * 1024 * 1024

# What a program needs to start. Never the settings: they have the password of the database.
_NEEDED = ("PATH", "SYSTEMROOT", "LD_LIBRARY_PATH", "LANG")


class SubprocessPdfInspector:
    """Implements ``app.application.knowledge.checks.PdfInspector``."""

    def __init__(
        self,
        *,
        max_pages: int = MAX_PAGES,
        seconds: float = SECONDS,
        memory_bytes: int = MEMORY_BYTES,
        program: str = PROGRAM,
    ) -> None:
        self._max_pages = max_pages
        self._seconds = seconds
        self._memory_bytes = memory_bytes
        self._program = program

    def inspect(self, path: Path) -> int:
        limits = (self._max_pages, self._memory_bytes, max(1, int(self._seconds)))
        folder = str(path.parent)
        environment = {name: os.environ[name] for name in _NEEDED if name in os.environ}
        try:
            done = subprocess.run(  # noqa: S603 - our own program, and no shell
                [sys.executable, "-m", self._program, str(path), *map(str, limits)],
                cwd=BACKEND,
                env={**environment, "TEMP": folder, "TMP": folder, "TMPDIR": folder},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=self._seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise CheckFailedError(JobProblem.LIMIT_REACHED) from None
        try:
            found = json.loads(done.stdout)
            if "refusal" in found:
                raise FileRefusedError(Refusal(found["refusal"]))
            if "problem" in found:
                raise CheckFailedError(JobProblem(found["problem"]))
            return int(found["pages"])
        except (ValueError, TypeError, KeyError):
            # It crashed, or was stopped by a limit that leaves no time for an answer.
            logger.warning("a PDF could not be inspected", extra={"exit_code": done.returncode})
            raise CheckFailedError(JobProblem.READING_FAILED) from None
