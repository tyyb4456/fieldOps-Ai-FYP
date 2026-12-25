"""``search_technical_knowledge`` for the investigation agent (Doc 09 §15, Doc 07 §10.6).

The model chooses only the query and the allowed filters. The scope comes from the backend. Each
evidence item gets an ID that is valid in this investigation only, and the register keeps what
was returned, so that the citations of the answer can be checked against it.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, ConfigDict, Field

from app.application.knowledge.retrieval import (
    MAX_RESULTS,
    QUERY_LENGTH,
    ContentType,
    Evidence,
    KnowledgeRetrieval,
    SearchRequest,
    SearchResult,
    SearchScope,
)
from app.domain.knowledge.documents import DocType

TOOL_NAME = "search_technical_knowledge"
# The longest excerpt that reaches the model.
EXCERPT_LENGTH = 1200


class SearchArguments(BaseModel):
    """What the model may choose. Anything else is refused."""

    model_config = ConfigDict(extra="forbid")

    query: Annotated[str, Field(min_length=1, max_length=QUERY_LENGTH)]
    doc_type: DocType | None = None
    content_type: ContentType | None = None
    limit: Annotated[int, Field(ge=1, le=MAX_RESULTS)] = MAX_RESULTS


@dataclass(slots=True)
class EvidenceRegister:
    """What the searches of one investigation returned, by evidence ID."""

    searches: int = 0
    items: dict[str, Evidence] = field(default_factory=dict)

    def add(self, evidence: Evidence) -> str:
        evidence_id = f"ev-{len(self.items) + 1}"
        self.items[evidence_id] = evidence
        return evidence_id

    def references(self, evidence_ids: frozenset[str]) -> tuple[dict[str, object], ...]:
        """Source references of the cited items, without their text (Doc 03 §4.12)."""
        found: list[dict[str, object]] = []
        for evidence_id in sorted(evidence_ids):
            item = self.items[evidence_id]
            found.append(
                {
                    "evidence_id": evidence_id,
                    "document_title": item.document_title,
                    "document_version": item.document_version,
                    "section": item.section,
                    "document_version_id": None
                    if item.document_version_id is None
                    else str(item.document_version_id),
                    "chunk_id": None if item.chunk_id is None else str(item.chunk_id),
                }
            )
        return tuple(found)


def _compact(evidence_id: str, item: Evidence) -> dict[str, object]:
    return {
        "evidence_id": evidence_id,
        "title": item.document_title,
        "version": item.document_version,
        "section": item.section,
        "excerpt": item.excerpt[:EXCERPT_LENGTH],
        "applicability": item.applicability,
        "superseded": item.superseded,
        "low_quality": item.low_quality,
    }


def search_content(
    result: SearchResult, register: EvidenceRegister, limit: int
) -> tuple[dict[str, object], list[str]]:
    """What a model gets of a search, and the IDs in it. Also used by the Technician Agent."""
    returned = [(register.add(item), item) for item in result.results[:limit]]
    content: dict[str, object] = {
        "available": result.available,
        "results": [_compact(evidence_id, item) for evidence_id, item in returned],
    }
    if result.note is not None:
        content["note"] = result.note
    if result.identifiers_not_found:
        content["identifiers_not_found"] = list(result.identifiers_not_found)
    return content, [evidence_id for evidence_id, _ in returned]


def search_tool(
    retrieval: KnowledgeRetrieval,
    scope: SearchScope,
    register: EvidenceRegister,
    *,
    before: Callable[[], None] = lambda: None,
) -> BaseTool:
    """``before`` runs first, for example to stop when the time is up."""

    def search(**arguments: Any) -> tuple[str, list[str]]:
        before()
        checked = SearchArguments.model_validate(arguments)
        register.searches += 1
        result = retrieval.search(
            scope,
            SearchRequest(
                query=checked.query,
                doc_type=checked.doc_type,
                content_type=checked.content_type,
                limit=checked.limit,
            ),
        )
        content, evidence_ids = search_content(result, register, checked.limit)
        return json.dumps(content, ensure_ascii=False), evidence_ids

    return StructuredTool.from_function(
        func=search,
        name=TOOL_NAME,
        description=(
            "Searches the approved technical knowledge of the company: manuals, procedures, "
            "safety instructions, error codes, and parts. Returns short excerpts, each with an "
            "evidence_id to cite. An empty result means that the knowledge base has no answer."
        ),
        args_schema=SearchArguments,
        response_format="content_and_artifact",
    )
