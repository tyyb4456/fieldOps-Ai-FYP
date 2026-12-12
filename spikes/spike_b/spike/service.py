"""KnowledgeRetrievalService: the only way the agent tool reaches the store. Scope comes from TrustedScope
(server context); query text never changes filters. Thin: PGVectorStore does the vector/keyword/fusion work."""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field

from langchain_core.documents import Document
from langchain_postgres import PGVectorStore

from spike.store import hybrid_config

MAX_QUERY_CHARS = 300
MAX_LIMIT = 5
# Doc 09 §15 allowlist -> our columns. manual/parts are document types; procedure/safety are content types.
DOC_TYPE_FILTERS = {
    "manual": {"doc_type": {"$eq": "manual"}},
    "parts": {"doc_type": {"$eq": "parts"}},
    "procedure": {"chunk_type": {"$eq": "procedure"}},
    "safety": {"chunk_type": {"$eq": "warning"}},
    "error_code": None,  # no column for it; codes are found by the keyword path
}
SEARCHABLE_STATUSES = ["active"]
# Exact identifiers: tokens with a digit and a letter (E1, F-12, S9301A, MS35058-22, 06R018-027, GL12)
# or numbers of 4+ characters (part numbers like 48085).
TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-]*[A-Za-z0-9]|[A-Za-z0-9]")


def _is_identifier(t: str) -> bool:
    return any(c.isdigit() for c in t) and (any(c.isalpha() for c in t) or len(t) >= 4)


class RetrievalArgumentError(ValueError):
    pass


@dataclass(frozen=True)
class TrustedScope:
    organization_id: uuid.UUID
    access_scopes: tuple[str, ...] = ("public", "internal")
    language: str = "en"
    actor: str = "technician:demo"


@dataclass
class SearchLog:
    entries: list[dict] = field(default_factory=list)

    def add(self, **kw) -> None:
        self.entries.append(kw)


# Codes written as a short word + number: "EC 53", "PC 08", "PC 0A", "Code 29", "FL 09".
SPACED_CODE_RE = re.compile(r"\b(?:[A-Z]{2,3}|[Cc]ode)\s+\d[0-9A-Za-z]{0,2}\b")


# Blink codes written in words: "three flashes", "6 blinks" (added after the first eval run: q24, q25).
BLINK_RE = re.compile(r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|\d{1,2})\s+(?:flash(?:es)?|blinks?)\b", re.I)


class SearchResult(list):
    """list[Document] plus the identifiers from the query that exist nowhere in the caller's scope."""

    missing_identifiers: list[str] = []


def exact_terms(query: str) -> list[str]:
    spaced = BLINK_RE.findall(query) + SPACED_CODE_RE.findall(query)
    rest = SPACED_CODE_RE.sub(" ", BLINK_RE.sub(" ", query))
    single = [t for t in TOKEN_RE.findall(rest) if _is_identifier(t)]
    return list(dict.fromkeys(spaced + single))


class KnowledgeRetrievalService:
    def __init__(self, store: PGVectorStore, *, min_similarity: float = 0.0, fts_mode: str = "codes",
                 primary_top_k: int = 20, secondary_top_k: int = 20, log: SearchLog | None = None) -> None:
        self.store = store
        self.min_similarity = min_similarity
        self.fts_mode = fts_mode  # "codes": keyword path gets exact identifiers only; "full": whole query
        self.primary_top_k, self.secondary_top_k = primary_top_k, secondary_top_k
        self.log = log or SearchLog()

    @staticmethod
    def scope_filter(scope: TrustedScope, doc_type: str | None = None) -> dict:
        clauses: list[dict] = [
            {"$or": [{"organization_id": {"$eq": str(scope.organization_id)}},
                     {"organization_id": {"$exists": False}}]},
            {"status": {"$in": SEARCHABLE_STATUSES}},
            {"access_scope": {"$in": list(scope.access_scopes)}},
            {"language": {"$eq": scope.language}},
        ]
        if doc_type and DOC_TYPE_FILTERS[doc_type]:
            clauses.append(DOC_TYPE_FILTERS[doc_type])
        return {"$and": clauses}

    @staticmethod
    def validate(query: str, doc_type: str | None, limit: int) -> tuple[str, str | None, int]:
        if not isinstance(query, str) or not query.strip():
            raise RetrievalArgumentError("query must be a non-empty string")
        if len(query) > MAX_QUERY_CHARS:
            raise RetrievalArgumentError(f"query longer than {MAX_QUERY_CHARS} characters")
        if doc_type is not None and doc_type not in DOC_TYPE_FILTERS:
            raise RetrievalArgumentError(f"doc_type must be one of {sorted(DOC_TYPE_FILTERS)}")
        if not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            raise RetrievalArgumentError(f"limit must be 1..{MAX_LIMIT}")
        return query.strip(), doc_type, limit

    def search(self, scope: TrustedScope, query: str, doc_type: str | None = None, limit: int = MAX_LIMIT,
               mode: str = "hybrid") -> list[Document]:
        """mode: hybrid | vector | keyword. Returns [] when nothing relevant passes the gate."""
        query, doc_type, limit = self.validate(query, doc_type, limit)
        flt = self.scope_filter(scope, doc_type)
        t0 = time.perf_counter()
        terms = exact_terms(query)
        fts = " ".join(terms) if self.fts_mode == "codes" else query

        qvec = self.store.embeddings.embed_query(query) if mode != "keyword" else None
        def keyword(text: str, k: int) -> list[Document]:
            return self.store.similarity_search_by_vector(
                qvec or [0.0] * 768, k=k, filter=flt,
                hybrid_search_config=hybrid_config(fts_query=text, primary_top_k=0,
                                                   secondary_top_k=self.secondary_top_k))

        keyword_hits: list[Document] = []
        missing: list[str] = []
        if fts and mode in ("hybrid", "keyword"):
            keyword_hits = keyword(fts, limit)
            if not keyword_hits and self.fts_mode == "codes":
                # plainto_tsquery ANDs the terms: find out which identifiers are unknown, search with the rest
                missing = [t for t in terms if not keyword(t, 1)]
                known = [t for t in terms if t not in missing]
                if missing and known:
                    fts = " ".join(known)
                    keyword_hits = keyword(fts, limit)
        best_sim = None
        if qvec is not None:
            top = self.store.similarity_search_with_score_by_vector(qvec, k=1, filter=flt,
                                                                   hybrid_search_config=None)
            best_sim = 1.0 - top[0][1] if top else None

        relevant = bool(keyword_hits) or (best_sim is not None and best_sim >= self.min_similarity)
        if not relevant:
            docs: list[Document] = []
        elif mode == "keyword":
            docs = keyword_hits
        elif mode == "vector" or not fts:
            docs = self.store.similarity_search_by_vector(qvec, k=limit, filter=flt, hybrid_search_config=None)
        else:
            docs = self.store.similarity_search_by_vector(
                qvec, k=limit, filter=flt,
                hybrid_search_config=hybrid_config(fts_query=fts, primary_top_k=self.primary_top_k,
                                                   secondary_top_k=self.secondary_top_k))
        self.log.add(actor=scope.actor, organization_id=str(scope.organization_id), query=query, mode=mode,
                     fts_query=fts, filter=json.dumps(flt), best_similarity=best_sim,
                     keyword_hits=len(keyword_hits), missing_identifiers=missing, returned=[d.id for d in docs],
                     latency_ms=round((time.perf_counter() - t0) * 1000, 1))
        result = SearchResult(docs)
        result.missing_identifiers = missing
        return result
