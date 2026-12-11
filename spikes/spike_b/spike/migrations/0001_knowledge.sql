-- Spike B stand-in for the Alembic migration that owns the knowledge tables (Doc 03 §4.14, Doc 07 §9.2).
-- PGVectorStore never creates or alters these tables; it attaches with a column mapping.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS knowledge;

CREATE TABLE IF NOT EXISTS knowledge.knowledge_documents (
    id               uuid PRIMARY KEY,
    organization_id  uuid NULL,               -- NULL = platform-wide approved knowledge
    title            text NOT NULL,
    manufacturer     text,
    equipment_family text,
    source_uri       text,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS knowledge.knowledge_doc_versions (
    id            uuid PRIMARY KEY,
    document_id   uuid NOT NULL REFERENCES knowledge.knowledge_documents(id),
    revision      text NOT NULL,
    status        text NOT NULL CHECK (status IN ('draft','approved','active','superseded','revoked')),
    content_hash  text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, revision)
);

-- The table PGVectorStore reads and writes. Metadata are real columns so filters are indexed.
CREATE TABLE IF NOT EXISTS knowledge.knowledge_chunks (
    id                  uuid PRIMARY KEY,                 -- id_column
    content             text NOT NULL,                    -- content_column
    embedding           vector(768) NOT NULL,             -- embedding_column (gemini-embedding-2 @ 768)
    content_tsv         tsvector,                         -- written by PGVectorStore on insert (hybrid)
    organization_id     uuid NULL,
    document_id         uuid NOT NULL REFERENCES knowledge.knowledge_documents(id),
    document_version_id uuid NOT NULL REFERENCES knowledge.knowledge_doc_versions(id),
    doc_type            text NOT NULL,
    status              text NOT NULL,                    -- denormalised from the version for filtering
    access_scope        text NOT NULL DEFAULT 'internal',
    language            text NOT NULL DEFAULT 'en',
    manufacturer        text,
    equipment_family    text,
    equipment_model     text,
    revision            text,
    title               text,
    section_path        text,
    page_start          integer,
    page_end            integer,
    start_index         integer,
    chunk_index         integer NOT NULL,
    chunk_type          text,
    embedding_model     text NOT NULL,
    content_hash        text NOT NULL,
    langchain_metadata  jsonb                             -- metadata_json_column (anything not a column)
);

CREATE INDEX IF NOT EXISTS kc_scope_idx   ON knowledge.knowledge_chunks (organization_id, status, doc_type);
CREATE INDEX IF NOT EXISTS kc_version_idx ON knowledge.knowledge_chunks (document_version_id);
CREATE INDEX IF NOT EXISTS kc_model_idx   ON knowledge.knowledge_chunks (equipment_model);
CREATE INDEX IF NOT EXISTS kc_tsv_idx     ON knowledge.knowledge_chunks USING gin (content_tsv);
CREATE INDEX IF NOT EXISTS kc_hnsw_idx    ON knowledge.knowledge_chunks USING hnsw (embedding vector_cosine_ops);

-- Keyword-path normalisation (found in the spike): PostgreSQL's default parser reads "F1/LED1" as one
-- file-path token, so the code F1 is never matched. PGVectorStore writes to_tsvector(content) itself; this
-- trigger rebuilds it from content with '/' split, so codes written as "F1/LED1" or "E7/LED1" are found.
CREATE OR REPLACE FUNCTION knowledge.kc_tsv() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.content_tsv := to_tsvector('pg_catalog.english', regexp_replace(NEW.content, '[/\\|]', ' ', 'g'));
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS kc_tsv_trg ON knowledge.knowledge_chunks;
CREATE TRIGGER kc_tsv_trg BEFORE INSERT OR UPDATE OF content ON knowledge.knowledge_chunks
    FOR EACH ROW EXECUTE FUNCTION knowledge.kc_tsv();
