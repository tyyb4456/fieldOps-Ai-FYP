"""The program that reads the text of some pages, in a process of its own (Doc 11 §7.1).

    python -m app.infrastructure.knowledge.read_pdf <file> <pages> <memory> <seconds>

``pages`` are numbers with commas. It prints one line of JSON: ``{"pages": [[12, "text"], ...]}``,
or ``{"problem": "limit_reached"}``. Whatever else happens means that it did not work.
``inspector.py`` starts it.
"""

import sys
from pathlib import Path

from app.application.knowledge.documents import UnreadableDocumentError
from app.domain.knowledge.documents import MAX_PAGE_CHARACTERS, JobProblem
from app.infrastructure.knowledge.inspect_pdf import answer_with


def _read(path: Path, numbers: list[int]) -> dict[str, object]:
    # Only here: the limits count already.
    from app.infrastructure.knowledge.pdf import read_pages

    try:
        pages = read_pages(path, numbers)
    except UnreadableDocumentError:
        return {"problem": JobProblem.READING_FAILED.value}
    if any(len(page.text) > MAX_PAGE_CHARACTERS for page in pages):
        return {"problem": JobProblem.LIMIT_REACHED.value}
    return {"pages": [[page.number, page.text] for page in pages]}


def main(arguments: list[str]) -> None:
    path, pages, memory, seconds = arguments
    answer_with(
        lambda: _read(Path(path), [int(number) for number in pages.split(",")]),
        memory_bytes=int(memory),
        cpu_seconds=int(seconds),
    )


if __name__ == "__main__":
    main(sys.argv[1:])
