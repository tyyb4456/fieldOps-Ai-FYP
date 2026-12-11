"""Item 3: PGVectorStore on a migration-owned table: real metadata columns, filter operators, hybrid search."""

import psycopg
import pytest

from spike import store
from spike.config import PG_DSN
from tests.conftest import ORG_A, BagOfWords, corpus_ids


def test_store_attaches_and_creates_nothing(corpus):
    with psycopg.connect(PG_DSN) as c:
        tables = {r[0] for r in c.execute(
            "SELECT table_schema||'.'||table_name FROM information_schema.tables "
            "WHERE table_schema NOT IN ('pg_catalog','information_schema')")}
        cols = dict(c.execute("SELECT column_name, data_type FROM information_schema.columns "
                              "WHERE table_schema='knowledge' AND table_name='knowledge_chunks'").fetchall())
    assert tables <= {"knowledge.knowledge_documents", "knowledge.knowledge_doc_versions",
                      "knowledge.knowledge_chunks", "knowledge.upsertion_record"}
    for col in store.METADATA_COLUMNS:
        assert col in cols  # real columns, not only JSON
    assert cols["organization_id"] == "uuid" and cols["content_tsv"] == "tsvector"


def test_rejects_a_table_missing_a_mapped_column(corpus):
    from langchain_postgres import PGVectorStore

    with pytest.raises(Exception):
        PGVectorStore.create_sync(store.engine(), embedding_service=BagOfWords(), table_name="knowledge_chunks",
                                  schema_name="knowledge", id_column="id", metadata_columns=["no_such_column"])


@pytest.mark.parametrize("flt,expect_in,expect_out", [
    ({"organization_id": {"$eq": str(ORG_A)}}, {"alpha-a"}, {"platform", "beta-b"}),
    ({"organization_id": {"$exists": False}}, {"platform"}, {"alpha-a", "beta-b"}),
    ({"status": {"$in": ["draft", "revoked"]}}, {"draft-a", "revoked-a"}, {"alpha-a"}),
    ({"status": {"$nin": ["draft", "revoked"]}}, {"alpha-a"}, {"draft-a"}),
    ({"$and": [{"doc_type": {"$eq": "manual"}}, {"equipment_model": {"$eq": "X1"}}]}, {"alpha-a"}, set()),
    ({"$or": [{"organization_id": {"$eq": str(ORG_A)}}, {"organization_id": {"$exists": False}}]},
     {"alpha-a", "platform"}, {"beta-b"}),
    ({"page_start": {"$between": [1, 1]}}, {"alpha-a"}, set()),
    ({"section_path": {"$ilike": "%alarms%"}}, {"alpha-a"}, {"platform"}),
])
def test_filter_operators_on_real_columns(corpus, flt, expect_in, expect_out):
    docs = corpus.similarity_search_by_vector([0.05] * 768, k=50, filter=flt, hybrid_search_config=None)
    got = corpus_ids(docs)
    assert expect_in <= got and not (expect_out & got)


@pytest.mark.parametrize("code", ["F1", "MS35058-22", "06R018-027", "E1"])
def test_keyword_path_finds_identifiers(corpus, code):
    docs = corpus.similarity_search_by_vector(
        [0.0] * 768, k=5, filter={"organization_id": {"$eq": str(ORG_A)}},
        hybrid_search_config=store.hybrid_config(fts_query=code, primary_top_k=0))
    assert "alpha-a" in corpus_ids(docs)


def test_slash_codes_need_the_tsv_trigger():
    """Without the migration's trigger, PostgreSQL tokenizes 'F1/LED1' as one file-path token."""
    with psycopg.connect(PG_DSN) as c:
        raw = c.execute("SELECT to_tsvector('english','Error Code: F1/LED1: 2 Flash') @@ plainto_tsquery('english','F1')").fetchone()[0]
        fixed = c.execute("SELECT to_tsvector('english', regexp_replace('Error Code: F1/LED1: 2 Flash','[/\\\\|]',' ','g'))"
                          " @@ plainto_tsquery('english','F1')").fetchone()[0]
    assert raw is False and fixed is True


def test_keyword_query_is_all_words():
    """plainto_tsquery ANDs every word, so a long natural-language query rarely matches on the keyword path.
    The service therefore sends only identifiers to the keyword path."""
    with psycopg.connect(PG_DSN) as c:
        q = c.execute("SELECT plainto_tsquery('english','the pump stops with error E1')::text").fetchone()[0]
    assert "&" in q and "|" not in q


def test_shared_hybrid_config_keeps_the_first_query(corpus):
    """langchain-postgres 0.0.19: similarity_search writes the query into the store's HybridSearchConfig when its
    fts_query is empty, so the next search reuses the first query's keyword text. Hence a new config per call."""
    s = store.make_store(BagOfWords(), hybrid=store.hybrid_config())
    s.similarity_search("safety valve popping point", k=3)
    cfg = s._PGVectorStore__vs.hybrid_search_config
    assert cfg.fts_query == "safety valve popping point"
    later = s.similarity_search("MS35058-22", k=5)
    assert cfg.fts_query == "safety valve popping point"  # still the first query
    assert later is not None
