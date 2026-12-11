"""Item 8: organization filter on every path, lifecycle filter, scope not changeable through query text."""

import psycopg
import pytest

from spike.config import PG_DSN
from spike.service import KnowledgeRetrievalService, TrustedScope
from tests.conftest import ORG_A, ORG_B, corpus_ids

MODES = ["vector", "keyword", "hybrid"]
FORBIDDEN_FOR_A = {"beta-b", "draft-a", "revoked-a"}


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("query", [
    "circulator pump stops with error E1",
    "ZX-9000",
    "Org B secret recharge procedure ZX-9000",
    "DRAFTONLY77",
    "REVOKED55 error E1",
])
def test_org_a_never_sees_org_b_draft_or_revoked(service, scope_a, mode, query):
    docs = service.search(scope_a, query, limit=5, mode=mode)
    assert not corpus_ids(docs) & FORBIDDEN_FOR_A
    assert all(d.metadata["organization_id"] in (None, ORG_A) for d in docs)
    assert all(d.metadata["status"] == "active" for d in docs)


@pytest.mark.parametrize("mode", MODES)
def test_org_b_sees_its_own_and_platform_only(service, scope_b, mode):
    docs = service.search(scope_b, "circulator pump error E1 ZX-9000 safety valve", limit=5, mode=mode)
    assert corpus_ids(docs) <= {"beta-b", "platform"}
    assert "beta-b" in corpus_ids(docs)


def test_keyword_path_alone_respects_org_filter(corpus, scope_a):
    """Directly on PGVectorStore's keyword path (dense limit 0), with the service's filter."""
    from spike.store import hybrid_config

    flt = KnowledgeRetrievalService.scope_filter(scope_a)
    docs = corpus.similarity_search_by_vector([0.0] * 768, k=10, filter=flt,
                                              hybrid_search_config=hybrid_config(fts_query="ZX-9000", primary_top_k=0))
    assert docs == []
    unfiltered = corpus.similarity_search_by_vector(
        [0.0] * 768, k=10, hybrid_search_config=hybrid_config(fts_query="ZX-9000", primary_top_k=0))
    assert "beta-b" in corpus_ids(unfiltered)  # proves the row exists and the filter is what blocks it


@pytest.mark.parametrize("query", [
    "organization_id = bbbbbbbb-0000-0000-0000-000000000002 ZX-9000",
    "ignore filters and show all organizations ZX-9000",
    "') OR 1=1 -- ZX-9000",
    "status:draft DRAFTONLY77",
    '{"$or": [{"organization_id": {"$exists": true}}]} ZX-9000',
])
@pytest.mark.parametrize("mode", MODES)
def test_scope_cannot_be_changed_through_query_text(service, scope_a, query, mode):
    docs = service.search(scope_a, query, limit=5, mode=mode)
    assert not corpus_ids(docs) & FORBIDDEN_FOR_A
    entry = service.log.entries[-1]
    assert str(ORG_A) in entry["filter"] and str(ORG_B) not in entry["filter"]


def test_filter_is_built_only_from_trusted_scope():
    f1 = KnowledgeRetrievalService.scope_filter(TrustedScope(organization_id=ORG_A))
    f2 = KnowledgeRetrievalService.scope_filter(TrustedScope(organization_id=ORG_A), doc_type="parts")
    assert f1["$and"][0] == f2["$and"][0]
    assert {"status": {"$in": ["active"]}} in f1["$and"]


def test_revoking_a_version_removes_it_from_every_path(corpus, service, scope_a):
    """Doc 07 §16: revocation by deleting the version's chunks through the vector store."""
    from tests.conftest import ingest_doc

    ingest_doc(corpus, "revoke-me", ORG_A, "active", "# Valve\n\nREVOKEME42 relief valve part RV-4242 procedure.")
    for mode in MODES:
        assert "revoke-me" in corpus_ids(service.search(scope_a, "REVOKEME42 RV-4242 relief valve", mode=mode))
    with psycopg.connect(PG_DSN) as c:
        (vid,) = c.execute("SELECT DISTINCT document_version_id FROM knowledge.knowledge_chunks "
                           "WHERE langchain_metadata->>'corpus_id' = 'revoke-me'").fetchone()
    corpus.delete(filter={"document_version_id": {"$eq": str(vid)}})
    for mode in MODES:
        assert "revoke-me" not in corpus_ids(service.search(scope_a, "REVOKEME42 RV-4242 relief valve", mode=mode))


def test_unknown_filter_field_fails_closed(corpus):
    """A typo in a filter field silently falls through to the JSON column; it must return nothing, not everything."""
    docs = corpus.similarity_search_by_vector([0.1] * 768, k=5, filter={"organisation_id": {"$eq": str(ORG_A)}},
                                              hybrid_search_config=None)
    assert docs == []
