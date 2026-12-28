"""The contract of the search behind the knowledge tools and the Knowledge screens (Doc 07 §10,
Doc 09 §14 and §15). ``search.py`` implements it.

The caller supplies only the query and the allowed filters. The scope (organization, audience,
complaint, work order, equipment, stage) comes from the backend and is never chosen by an agent.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from app.domain.knowledge.documents import Audience, DocType, Equipment

NO_KNOWLEDGE = "no relevant approved knowledge found"
# Not the same: a part of the search did not work, so nobody knows whether there is an answer.
NOT_FULLY_SEARCHED = (
    "the search does not fully work now: only exact codes, part numbers and models were searched"
    " in some or all documents, so a document with the answer may exist"
)
QUERY_LENGTH = 300
MAX_RESULTS = 5


class Applies(StrEnum):
    """Whether a document is about the equipment that the question is about."""

    THIS_EQUIPMENT = "this_equipment"
    OTHER_EQUIPMENT = "other_equipment"
    # It names no models.
    ALL_EQUIPMENT = "all_equipment"


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchScope:
    """Set by the backend."""

    organization_id: UUID
    # Who reads the answer. Customers get only what is marked for them.
    audience: Audience
    complaint_id: UUID | None = None
    work_order_id: UUID | None = None
    asset_manufacturer: str | None = None
    asset_model: str | None = None
    stage: str | None = None
    # The person who asks: their searches are limited. None for our own work.
    asked_by: UUID | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchRequest:
    """Set by the agent or the person, and checked before it gets here."""

    query: str
    doc_type: DocType | None = None
    limit: int = MAX_RESULTS

    def __post_init__(self) -> None:
        if not self.query.strip() or len(self.query) > QUERY_LENGTH:
            raise ValueError("the query must have 1 to 300 characters")
        if not 1 <= self.limit <= MAX_RESULTS:
            raise ValueError("the limit must be 1 to 5")


@dataclass(frozen=True, slots=True, kw_only=True)
class Evidence:
    """One compact part of a document. Never a whole document."""

    document_id: UUID
    document_version_id: UUID
    # Of the best piece. It is gone when the version is superseded; the pages stay true.
    chunk_id: UUID
    document_title: str
    # The revision of the manufacturer, or "Version 2".
    document_version: str
    doc_type: DocType
    section: str | None
    page_start: int
    page_end: int
    excerpt: str
    # Its end is missing.
    is_cut: bool = False
    equipment: tuple[Equipment, ...] = ()
    # None: the question is about no certain equipment.
    applies: Applies | None = None
    # A page of it has signs that nobody can read.
    low_quality: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchResult:
    results: tuple[Evidence, ...] = ()
    # Error codes, part numbers, or models from the query that no visible document contains.
    identifiers_not_found: tuple[str, ...] = ()
    # False: something could not be searched by meaning, so an empty result says nothing.
    complete: bool = True

    @property
    def note(self) -> str | None:
        if not self.complete:
            return NOT_FULLY_SEARCHED
        return None if self.results else NO_KNOWLEDGE


class KnowledgeRetrieval(Protocol):
    def search(self, scope: SearchScope, request: SearchRequest) -> SearchResult: ...


class StubKnowledgeRetrieval:
    """For a server or a test without a search. It never says that no document has the answer."""

    def search(self, scope: SearchScope, request: SearchRequest) -> SearchResult:
        return SearchResult(complete=False)
