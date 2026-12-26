"""A part of a document, as a search gives it."""

from collections.abc import Callable
from itertools import count
from typing import Any
from uuid import uuid4

from app.application.knowledge.retrieval import Evidence
from app.domain.knowledge.documents import DocType

# The IDs that a test expects, in the order of the searches.
EV_1, EV_2, EV_3 = "ev-00000001", "ev-00000002", "ev-00000003"


def numbered() -> Callable[[int], str]:
    """In place of ``secrets.token_hex``, so that a model of a test can cite something."""
    numbers = count(1)
    return lambda size: f"{next(numbers):0{size * 2}x}"


def evidence(**values: Any) -> Evidence:
    return Evidence(
        **{
            "document_id": uuid4(),
            "document_version_id": uuid4(),
            "chunk_id": uuid4(),
            "document_title": "HP-200 manual",
            "document_version": "3",
            "doc_type": DocType.MANUAL,
            "section": None,
            "page_start": 12,
            "page_end": 12,
            "excerpt": "E4 means the fan is blocked.",
            **values,
        }
    )
