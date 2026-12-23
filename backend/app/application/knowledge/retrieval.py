"""The retrieval service behind ``search_technical_knowledge`` (Doc 07 §10.6, Doc 09 §15).

Until Phase 10 there is only the contract and a stub that says that nothing can be searched.
Phase 10 adds the real service behind the same port, and nothing that calls it changes.

The caller supplies only the query and the allowed filters. The scope (organization, complaint,
work order, equipment, stage) comes from the backend and is never chosen by an agent.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID

NO_KNOWLEDGE = "no relevant approved knowledge found"
# Not the same: nobody has looked, because there is nothing to search yet.
KNOWLEDGE_UNAVAILABLE = (
    "knowledge unavailable: the manuals and procedures are not in the app yet, so nothing was"
    " searched"
)
QUERY_LENGTH = 300
MAX_RESULTS = 5


class DocType(StrEnum):
    MANUAL = "manual"
    PARTS = "parts"


class ContentType(StrEnum):
    PROCEDURE = "procedure"
    SAFETY = "safety"
    ERROR_CODE = "error_code"


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchScope:
    """Set by the backend."""

    organization_id: UUID
    complaint_id: UUID | None = None
    work_order_id: UUID | None = None
    asset_model: str | None = None
    stage: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchRequest:
    """Set by the agent, and checked before it gets here."""

    query: str
    doc_type: DocType | None = None
    content_type: ContentType | None = None
    limit: int = MAX_RESULTS

    def __post_init__(self) -> None:
        if not self.query.strip() or len(self.query) > QUERY_LENGTH:
            raise ValueError("the query must have 1 to 300 characters")
        if not 1 <= self.limit <= MAX_RESULTS:
            raise ValueError("the limit must be 1 to 5")


@dataclass(frozen=True, slots=True, kw_only=True)
class Evidence:
    """One compact piece of a document. Never a whole document."""

    document_title: str
    document_version: str
    section: str | None
    excerpt: str
    applicability: str | None = None
    superseded: bool = False
    low_quality: bool = False
    # Where it comes from, so that a citation can be checked later.
    document_version_id: UUID | None = None
    chunk_id: UUID | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchResult:
    results: tuple[Evidence, ...] = ()
    # Error codes, part numbers, or models from the query that no visible document contains.
    identifiers_not_found: tuple[str, ...] = ()
    # False: there is no knowledge to search, which says nothing about the question.
    available: bool = True

    @property
    def note(self) -> str | None:
        if not self.available:
            return KNOWLEDGE_UNAVAILABLE
        return None if self.results else NO_KNOWLEDGE


class KnowledgeRetrieval(Protocol):
    def search(self, scope: SearchScope, request: SearchRequest) -> SearchResult: ...


class StubKnowledgeRetrieval:
    """Until Phase 10 there is no approved knowledge, and every search says so."""

    def search(self, scope: SearchScope, request: SearchRequest) -> SearchResult:
        return SearchResult(available=False)
