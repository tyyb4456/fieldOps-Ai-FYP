"""The search in the approved documents (Doc 07 §10, ADR 0014).

Exact codes first, then meaning, in the order of ``ranking.py``. When no document has a code of the
question, a second model reads the nearest pieces together with it. It decides about their order,
and whether any of them is an answer. Both models run on this computer, outside of a transaction.
"""

import logging
import re
import time
from collections.abc import Mapping, Sequence
from uuid import UUID

from app.application.knowledge.checks import CheckFailedError
from app.application.knowledge.documents import Embedder, Reranker
from app.application.knowledge.events import knowledge_worker
from app.application.knowledge.identifiers import identifiers
from app.application.knowledge.ranking import Candidate, Hit, rank
from app.application.knowledge.registry import FoundChunk, FoundText
from app.application.knowledge.retrieval import (
    Applies,
    Evidence,
    SearchRequest,
    SearchResult,
    SearchScope,
)
from app.application.limits import Limited, Limits, NoLimits
from app.application.ports import UnitOfWorkFactory
from app.domain.knowledge.documents import Equipment

logger = logging.getLogger(__name__)

# The nearest pieces that take part in the ranking, besides all with an exact code.
NEAREST = 20
# Below this, nothing is close enough. It belongs to one model and is measured for each
# (ADR 0014, decision 26). ``fake`` only counts the same words.
MIN_SIMILARITY = {"bge-small-en-v1.5": 0.69, "fake": 0.30}
_FOR_AN_UNKNOWN_MODEL = 0.70
# The same for the scores of the reranker, "ms-marco-MiniLM-L6-v2". Chosen with the questions of
# Part A only (ADR 0014, Part F).
MIN_SCORE = -3.0
# In characters: three whole pieces, and what one search may give to a model.
EXCERPT_LENGTH = 4500
TOGETHER = 12_000
# Two pieces of a text share its end and its beginning.
_MOST_OVERLAP = 400
_LEAST_OVERLAP = 20


class KnowledgeSearch:
    """Implements ``KnowledgeRetrieval``. It does not check who is asking: its callers do, and
    say in the scope what this person may find."""

    def __init__(
        self,
        open_unit_of_work: UnitOfWorkFactory,
        embedder: Embedder,
        reranker: Reranker | None = None,
        limits: Limits | None = None,
    ) -> None:
        self._open_unit_of_work = open_unit_of_work
        self._embedder = embedder
        self._reranker = reranker
        self._limits = limits or NoLimits()

    def search(self, scope: SearchScope, request: SearchRequest) -> SearchResult:
        self._limits.take(Limited.SEARCHES, scope.asked_by)
        started = time.perf_counter()
        terms = identifiers(request.query)
        model, vector = self._embed(request.query)
        actor = knowledge_worker(scope.organization_id)
        with self._open_unit_of_work(actor) as uow:
            found = uow.knowledge.find_chunks(
                scope.audience,
                terms=terms,
                model=model,
                vector=vector,
                doc_type=request.doc_type,
                nearest=NEAREST,
            )
            to_read = self._to_read(found.chunks, vector)
            read = uow.knowledge.chunk_texts([one.id for one in to_read]) if to_read else {}
        known = {term for chunk in found.chunks for term in chunk.terms} | set(found.known)
        scores = self._scores(request.query, read) if read else None
        hits = _ranked(found.chunks, scope, request.limit, model, scores)
        # Read again: a version can be revoked while the second model reads.
        with self._open_unit_of_work(actor) as uow:
            texts = uow.knowledge.chunk_texts([_id(one) for hit in hits for one in hit.pieces])
        result = SearchResult(
            results=_evidence(hits, texts, scope),
            identifiers_not_found=tuple(term for term in terms if term not in known),
            complete=vector is not None and not found.has_other_models,
        )
        # Never the question: people write names and addresses into it.
        logger.info(
            "knowledge searched",
            extra={
                "organization_id": str(scope.organization_id),
                "stage": scope.stage,
                "audience": scope.audience.value,
                "doc_type": request.doc_type,
                "chunk_ids": [str(one.chunk_id) for one in result.results],
                "complete": result.complete,
                "reranked": scores is not None,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            },
        )
        return result

    def _embed(self, query: str) -> tuple[str | None, Sequence[float] | None]:
        """Without a model, exact codes can still be found."""
        try:
            return self._embedder.name, self._embedder.embed_query(query)
        except CheckFailedError as error:
            logger.warning("a question was not embedded", extra={"problem": error.problem.value})
            return None, None

    def _to_read(
        self, chunks: Sequence[FoundChunk], vector: Sequence[float] | None
    ) -> Sequence[FoundChunk]:
        """Where a code is found, the order by codes is as good, and quicker."""
        if self._reranker is None or vector is None or any(chunk.terms for chunk in chunks):
            return ()
        return chunks

    def _scores(self, query: str, read: Mapping[UUID, FoundText]) -> Mapping[UUID, float] | None:
        """Without the second model, the similarity decides."""
        if self._reranker is None:
            return None
        try:
            scores = self._reranker.scores(query, [one.text for one in read.values()])
        except CheckFailedError as error:
            logger.warning("a search was not reranked", extra={"problem": error.problem.value})
            return None
        return dict(zip(read, scores, strict=True))


def _id(candidate: Candidate) -> UUID:
    return UUID(candidate.id)


def _ranked(
    chunks: Sequence[FoundChunk],
    scope: SearchScope,
    limit: int,
    model: str | None,
    scores: Mapping[UUID, float] | None,
) -> tuple[Hit, ...]:
    return rank(
        (
            Candidate(
                id=str(chunk.id),
                document=str(chunk.document_version_id),
                position=chunk.position,
                section=chunk.section,
                kind=chunk.kind,
                similarity=chunk.similarity if scores is None else scores[chunk.id],
                identifiers=len(chunk.terms),
                own_model=applies(scope, chunk.equipment)
                in (Applies.THIS_EQUIPMENT, Applies.ALL_EQUIPMENT),
            )
            for chunk in chunks
            if scores is None or chunk.id in scores
        ),
        limit=limit,
        min_similarity=MIN_SIMILARITY.get(model or "", _FOR_AN_UNKNOWN_MODEL)
        if scores is None
        else MIN_SCORE,
    )


def _plain(name: str) -> str:
    """ "37 MAHA" and "37-maha" are the same model: people write both."""
    return re.sub(r"[\W_]+", "", name).casefold()


def applies(scope: SearchScope, equipment: Sequence[Equipment]) -> Applies | None:
    """It never hides anything: names are typed by hand, and the right manual could be missed."""
    if not scope.asset_model:
        return None
    if not equipment:
        return Applies.ALL_EQUIPMENT
    model = _plain(scope.asset_model)
    maker = _plain(scope.asset_manufacturer or "")
    is_own = any(
        _plain(one.model) == model and (not maker or _plain(one.manufacturer) == maker)
        for one in equipment
    )
    return Applies.THIS_EQUIPMENT if is_own else Applies.OTHER_EQUIPMENT


def _evidence(
    hits: Sequence[Hit], texts: Mapping[UUID, FoundText], scope: SearchScope
) -> tuple[Evidence, ...]:
    found: list[Evidence] = []
    space = TOGETHER
    for hit in hits:
        # A version can be revoked between the two queries. Then it is not found any more.
        pieces = [texts[_id(one)] for one in hit.pieces if _id(one) in texts]
        best = texts.get(_id(hit.best))
        if best is None or space <= 0:
            continue
        length = min(EXCERPT_LENGTH, space)
        whole = join([piece.text for piece in pieces])
        if len(whole) > length:
            # Rather without its neighbours than without the piece that answers the question.
            pieces, whole = [best], best.text
        excerpt = _cut(whole, length)
        space -= len(excerpt)
        found.append(
            Evidence(
                document_id=best.document_id,
                document_version_id=best.document_version_id,
                chunk_id=best.id,
                document_title=best.title,
                document_version=best.revision or f"Version {best.number}",
                doc_type=best.doc_type,
                section=best.section or None,
                page_start=min(piece.page_start for piece in pieces),
                page_end=max(piece.page_end for piece in pieces),
                excerpt=excerpt,
                is_cut=len(excerpt) < len(whole),
                equipment=best.equipment,
                applies=applies(scope, best.equipment),
                low_quality=any(piece.low_quality for piece in pieces),
            )
        )
    return tuple(found)


def _cut(text: str, length: int) -> str:
    """At the end of a line if there is one, so no value loses its last digit."""
    if len(text) <= length:
        return text
    short = text[:length]
    end = max(short.rfind("\n"), short.rfind(" "))
    return short[: end if end > 0 else length].rstrip()


def join(texts: Sequence[str]) -> str:
    """Neighbouring pieces as one text, without saying twice what both of them have."""
    joined = ""
    for text in texts:
        shared = next(
            (
                length
                for length in range(min(_MOST_OVERLAP, len(text), len(joined)), _LEAST_OVERLAP, -1)
                if joined.endswith(text[:length])
            ),
            0,
        )
        joined = f"{joined}{text[shared:]}" if shared else "\n\n".join(filter(None, (joined, text)))
    return joined
