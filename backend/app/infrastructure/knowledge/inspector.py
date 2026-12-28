"""Opens a PDF in another process, so that a file can neither stop nor read this one."""

import json
import logging
import os
import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.application.knowledge.checks import CheckFailedError, FileRefusedError
from app.application.knowledge.documents import Page
from app.config import BACKEND
from app.domain.knowledge.documents import MAX_PAGE_CHARACTERS, MAX_PAGES, JobProblem, Refusal
from app.infrastructure.knowledge.process_limits import hide_this_process

logger = logging.getLogger(__name__)

PROGRAM = "app.infrastructure.knowledge.inspect_pdf"
# The manuals of the evaluation (up to 213 pages and 37 MB) need 2 seconds and less than 64 MB.
SECONDS = 60
MEMORY_BYTES = 512 * 1024 * 1024

READING_PROGRAM = "app.infrastructure.knowledge.read_pdf"
# The slowest ten pages of the 12 manuals of the evaluation took 40 seconds, on a busy computer with
# two cores, and the most memory was 502 MB.
SECONDS_TO_START = 30
SECONDS_PER_PAGE = 9
# Windows counts the memory that is reserved. Linux counts addresses, and every thread takes many
# of them without using them.
READING_MEMORY_BYTES = (1 if sys.platform == "win32" else 4) * 1024**3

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
        found = _ask(
            self._program,
            path,
            str(self._max_pages),
            seconds=self._seconds,
            memory_bytes=self._memory_bytes,
            cpu_seconds=self._seconds,
        )
        if "refusal" in found:
            with _strictly():
                refusal = Refusal(found["refusal"])
            raise FileRefusedError(refusal)
        with _strictly():
            return int(found["pages"])


class SubprocessTextReader:
    """Implements ``app.application.knowledge.documents.TextReader``."""

    def __init__(
        self,
        *,
        seconds_to_start: float = SECONDS_TO_START,
        seconds_per_page: float = SECONDS_PER_PAGE,
        memory_bytes: int = READING_MEMORY_BYTES,
        program: str = READING_PROGRAM,
    ) -> None:
        self._seconds_to_start = seconds_to_start
        self._seconds_per_page = seconds_per_page
        self._memory_bytes = memory_bytes
        self._program = program

    def read(self, path: Path, numbers: Sequence[int]) -> tuple[Page, ...]:
        seconds = self._seconds_to_start + self._seconds_per_page * len(numbers)
        found = _ask(
            self._program,
            path,
            ",".join(map(str, numbers)),
            seconds=seconds,
            memory_bytes=self._memory_bytes,
            # It uses every core.
            cpu_seconds=seconds * (os.cpu_count() or 1),
        )
        with _strictly():
            pages = tuple(Page(int(number), _storable(text)) for number, text in found["pages"])
            if [page.number for page in pages] != list(numbers):
                raise ValueError("other pages than asked for")
        return pages


def _storable(text: str) -> str:
    """PostgreSQL takes no zero bytes and no halves of a character."""
    whole = text.replace("\0", "").encode("utf-8", errors="replace").decode("utf-8")
    if len(whole) > MAX_PAGE_CHARACTERS:
        raise ValueError("the program did not keep its limit")
    return whole


@contextmanager
def _strictly() -> Iterator[None]:
    """The process has read a file of a stranger, so its answer is not trusted either."""
    try:
        yield
    except (ValueError, TypeError, KeyError, AttributeError):
        raise CheckFailedError(JobProblem.READING_FAILED) from None


def _ask(
    program: str,
    path: Path,
    what: str,
    *,
    seconds: float,
    memory_bytes: int,
    cpu_seconds: float,
) -> dict[str, Any]:
    folder = str(path.parent)
    environment = {name: os.environ[name] for name in _NEEDED if name in os.environ}
    arguments = (str(path), what, str(memory_bytes), str(max(1, int(cpu_seconds))))
    try:
        hide_this_process()
    except OSError:
        logger.exception("the worker cannot protect itself, so no PDF is opened")
        raise CheckFailedError(JobProblem.READING_FAILED) from None
    try:
        done = subprocess.run(  # noqa: S603 - our own program, and no shell
            [sys.executable, "-m", program, *arguments],
            cwd=BACKEND,
            env={**environment, "TEMP": folder, "TMP": folder, "TMPDIR": folder},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise CheckFailedError(JobProblem.LIMIT_REACHED) from None
    try:
        found = json.loads(done.stdout)
        if not isinstance(found, dict):
            raise ValueError("no object")
        problem = JobProblem(found["problem"]) if "problem" in found else None
    except ValueError:
        # It crashed, or was stopped by a limit that leaves no time for an answer.
        logger.warning("a PDF could not be opened", extra={"exit_code": done.returncode})
        raise CheckFailedError(JobProblem.READING_FAILED) from None
    if problem is not None:
        raise CheckFailedError(problem)
    return found
