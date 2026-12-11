"""Database setup and PGVectorStore attached to our own (migration-owned) table."""

from __future__ import annotations

from functools import lru_cache

import psycopg
from langchain_core.embeddings import Embeddings
from langchain_postgres import PGEngine, PGVectorStore
from langchain_postgres.v2.hybrid_search_config import HybridSearchConfig, reciprocal_rank_fusion

from spike.config import DB_NAME, PG_ADMIN_DSN, PG_ASYNC_URL, PG_DSN, ROOT

SCHEMA, TABLE = "knowledge", "knowledge_chunks"
METADATA_COLUMNS = [
    "organization_id", "document_id", "document_version_id", "doc_type", "status", "access_scope",
    "language", "manufacturer", "equipment_family", "equipment_model", "revision", "title",
    "section_path", "page_start", "page_end", "start_index", "chunk_index", "chunk_type",
    "embedding_model", "content_hash",
]


def create_database(reset: bool = False) -> None:
    with psycopg.connect(PG_ADMIN_DSN, autocommit=True) as c:
        exists = c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (DB_NAME,)).fetchone()
        if exists and reset:
            c.execute(f"DROP DATABASE {DB_NAME} WITH (FORCE)")
            exists = None
        if not exists:
            c.execute(f"CREATE DATABASE {DB_NAME}")
    with psycopg.connect(PG_DSN, autocommit=True) as c:
        c.execute((ROOT / "spike" / "migrations" / "0001_knowledge.sql").read_text(encoding="utf-8"))


def truncate() -> None:
    with psycopg.connect(PG_DSN, autocommit=True) as c:
        c.execute("TRUNCATE knowledge.knowledge_chunks, knowledge.knowledge_doc_versions, "
                  "knowledge.knowledge_documents CASCADE")
        c.execute("DROP TABLE IF EXISTS public.upsertion_record")


@lru_cache(maxsize=1)
def engine() -> PGEngine:
    return PGEngine.from_connection_string(url=PG_ASYNC_URL)


def hybrid_config(fts_query: str = "", primary_top_k: int = 20, secondary_top_k: int = 20,
                  tsv_lang: str = "pg_catalog.english", fusion=reciprocal_rank_fusion,
                  **fusion_params) -> HybridSearchConfig:
    """Build a NEW config for every search call. PGVectorStore.asimilarity_search writes the query text into
    the config's fts_query when it is empty, and the fusion function writes fetch_top_k into its parameters,
    so a config shared across calls keeps the first query's keyword text (langchain-postgres 0.0.19)."""
    return HybridSearchConfig(
        tsv_column="content_tsv", tsv_lang=tsv_lang, fts_query=fts_query, fusion_function=fusion,
        fusion_function_parameters=dict(fusion_params), primary_top_k=primary_top_k,
        secondary_top_k=secondary_top_k, index_name="kc_tsv_idx",
    )


def make_store(embeddings: Embeddings, hybrid: HybridSearchConfig | None = None) -> PGVectorStore:
    """Attach to the existing table. PGVectorStore validates the columns; it does not create anything."""
    return PGVectorStore.create_sync(
        engine(), embedding_service=embeddings, table_name=TABLE, schema_name=SCHEMA,
        id_column="id", content_column="content", embedding_column="embedding",
        metadata_columns=METADATA_COLUMNS, metadata_json_column="langchain_metadata",
        hybrid_search_config=hybrid or hybrid_config(),
    )
