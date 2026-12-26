"""What looks at the file of a stranger (Doc 11 §7.1). The API never does: only a worker."""

from pathlib import Path
from typing import Protocol

from app.domain.knowledge.documents import JobProblem, Refusal

# Beside the file that is checked: the copy that people may open.
CLEANED_NAME = "cleaned.pdf"


class FileRefusedError(Exception):
    """Something is wrong with the file itself."""

    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


class CheckFailedError(Exception):
    """The check did not work, so nobody knows whether the file is good."""

    def __init__(self, problem: JobProblem) -> None:
        super().__init__(problem.value)
        self.problem = problem


class PdfInspector(Protocol):
    def inspect(self, path: Path) -> int:
        """Its number of pages. Raises ``FileRefusedError`` or ``CheckFailedError``.

        It also saves ``CLEANED_NAME`` beside the file, unless the file cannot be cleaned."""
        ...
