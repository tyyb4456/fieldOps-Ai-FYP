"""A part of a document, as a search gives it."""

from typing import Any
from uuid import uuid4

from app.application.knowledge.retrieval import Evidence
from app.domain.knowledge.documents import DocType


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
