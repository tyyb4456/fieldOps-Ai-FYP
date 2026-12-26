"""The program that opens a new PDF, in a process of its own (Doc 11 §7.1).

    python -m app.infrastructure.knowledge.inspect_pdf <file> <pages> <memory> <seconds>

It saves a copy without scripts and attachments beside the file (``CLEANED_NAME``), if it can. It
prints one line of JSON: ``{"pages": 12}``, ``{"refusal": "password"}`` or
``{"problem": "limit_reached"}``. Whatever else happens means that the check did not work.
``inspector.py`` starts it.
"""

import json
import os
import sys
from collections.abc import Callable
from pathlib import Path

from app.application.knowledge.checks import CLEANED_NAME
from app.application.knowledge.documents import UnreadableDocumentError
from app.domain.knowledge.documents import JobProblem
from app.infrastructure.knowledge.process_limits import limit_this_process


def _look(path: Path, pages: int) -> dict[str, object]:
    # Only here: the limits count already.
    from app.infrastructure.knowledge.pdf import count_pages, save_cleaned

    try:
        found = count_pages(path, limit=pages)
    except UnreadableDocumentError as error:
        return {"refusal": error.refusal.value}
    try:
        save_cleaned(path, path.with_name(CLEANED_NAME))
    except Exception:
        # The text can still be read and searched. Nobody can open the document, that is all.
        path.with_name(CLEANED_NAME).unlink(missing_ok=True)
    return {"pages": found}


def answer_with(
    work: Callable[[], dict[str, object]], *, memory_bytes: int, cpu_seconds: int
) -> None:
    """Prints what ``work`` has found, within these limits."""
    # The library also prints there. Only the answer may reach the caller.
    answer = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    limit_this_process(memory_bytes=memory_bytes, cpu_seconds=cpu_seconds)
    try:
        found = work()
    except MemoryError:
        found = {"problem": JobProblem.LIMIT_REACHED.value}
    with answer:
        answer.write(json.dumps(found))


def main(arguments: list[str]) -> None:
    path, pages, memory, seconds = arguments
    answer_with(
        lambda: _look(Path(path), int(pages)),
        memory_bytes=int(memory),
        cpu_seconds=int(seconds),
    )


if __name__ == "__main__":
    main(sys.argv[1:])
