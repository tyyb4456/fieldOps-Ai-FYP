"""What an answer or a finding is based on, as it is saved and shown.

The title and the page are kept as they were: an answer must show later too what it was made of.
Whether the document still counts is looked up whenever somebody reads the answer.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID


@dataclass(frozen=True, slots=True, kw_only=True)
class Source:
    document_id: UUID
    version_id: UUID
    title: str
    # The revision of the manufacturer, or "Version 2".
    version: str
    page_start: int
    page_end: int

    def for_people(self) -> dict[str, object]:
        return {
            "title": self.title,
            "version": self.version,
            "page_start": self.page_start,
            "page_end": self.page_end,
        }

    def as_json(self) -> dict[str, object]:
        return {
            "document_id": str(self.document_id),
            "version_id": str(self.version_id),
            **self.for_people(),
        }

    @classmethod
    def of(cls, saved: Mapping[str, Any]) -> "Source":
        return cls(
            document_id=UUID(saved["document_id"]),
            version_id=UUID(saved["version_id"]),
            title=saved["title"],
            version=saved["version"],
            page_start=saved["page_start"],
            page_end=saved["page_end"],
        )


class SourceState(StrEnum):
    CURRENT = "current"
    # A newer version counts now.
    REPLACED = "replaced"
    # Revoked, or its file is gone. Nobody should work with it.
    WITHDRAWN = "withdrawn"


@dataclass(frozen=True, slots=True, kw_only=True)
class ShownSource:
    source: Source
    state: SourceState
    # The version that this person can open, if there is one: of a replaced one, the newer one.
    opens: UUID | None = None
