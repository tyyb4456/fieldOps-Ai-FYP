"""``search_technical_knowledge`` for the investigation agent (Doc 09 §15, Doc 07 §10.6).

The model chooses only the query and the allowed filters. The scope comes from the backend. Each
evidence item gets an ID that is valid in this investigation only, and the register keeps what
was returned, so that the citations of the answer can be checked against it.
"""

import json
from collections.abc import Callable
from typing import Annotated, Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, ConfigDict, Field

from app.ai.citations import EvidenceRegister, without_ids
from app.application.knowledge.retrieval import (
    MAX_RESULTS,
    QUERY_LENGTH,
    Evidence,
    KnowledgeRetrieval,
    SearchRequest,
    SearchResult,
    SearchScope,
)
from app.domain.knowledge.documents import DocType

TOOL_NAME = "search_technical_knowledge"


class SearchArguments(BaseModel):
    """What the model may choose. Anything else is refused."""

    model_config = ConfigDict(extra="forbid")

    query: Annotated[str, Field(min_length=1, max_length=QUERY_LENGTH)]
    doc_type: DocType | None = None
    limit: Annotated[int, Field(ge=1, le=MAX_RESULTS)] = MAX_RESULTS


def _compact(evidence_id: str, item: Evidence) -> dict[str, object]:
    """Text of a document is data. What looks like one of our IDs in it is changed."""
    found: dict[str, object] = {
        "evidence_id": evidence_id,
        "title": without_ids(item.document_title),
        "version": without_ids(item.document_version),
        "pages": str(item.page_start)
        if item.page_start == item.page_end
        else f"{item.page_start}-{item.page_end}",
        "section": None if item.section is None else without_ids(item.section),
        "equipment": [without_ids(f"{one.manufacturer} {one.model}") for one in item.equipment]
        or "all equipment",
        "applies": item.applies,
        "excerpt": without_ids(item.excerpt),
        "excerpt_is_cut": item.is_cut or None,
        "some_signs_could_not_be_read": item.low_quality or None,
    }
    return {name: value for name, value in found.items() if value is not None}


def search_content(
    result: SearchResult, register: EvidenceRegister, limit: int
) -> tuple[dict[str, object], list[str]]:
    """What a model gets of a search, and the IDs in it. Also used by the agents of the
    chat."""
    returned = [(register.add(item), item) for item in result.results[:limit]]
    content: dict[str, object] = {
        "complete": result.complete,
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
            "evidence_id to cite. An empty result means that no document has an answer, but only "
            "if complete is true."
        ),
        args_schema=SearchArguments,
        response_format="content_and_artifact",
    )
