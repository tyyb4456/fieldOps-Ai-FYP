"""Registry rows + chunks for the spike corpus. Tenancy for the safety tests:
platform-wide (organization_id NULL): the US Army manuals; org A: most manufacturer manuals;
org B: the Carrier manual and the scanned TM copy (private to org B)."""

from __future__ import annotations

import hashlib
import json
import uuid

import psycopg
from langchain_core.documents import Document

from spike.config import CACHE, EMBED_DIMS, EMBED_MODEL, PG_DSN, corpus_docs
from spike.splitting import split_pages

ORG_A = uuid.UUID("aaaaaaaa-0000-0000-0000-000000000001")
ORG_B = uuid.UUID("bbbbbbbb-0000-0000-0000-000000000002")
NS = uuid.UUID("6f1c4e1e-5b1a-4a8e-9a57-0c1f00b5b000")
OWNER = {"tm5-642": None, "tm9-4520-260-23p": None, "carrier-37maha": ORG_B, "tm9-4520-260-23p-scanned": ORG_B}
EMBEDDING_TAG = f"{EMBED_MODEL}@{EMBED_DIMS}"


def owner_of(doc_id: str) -> uuid.UUID | None:
    return OWNER.get(doc_id, ORG_A)


def document_uuid(doc_id: str) -> uuid.UUID:
    return uuid.uuid5(NS, f"doc:{doc_id}")


def version_uuid(doc_id: str, revision: str) -> uuid.UUID:
    return uuid.uuid5(NS, f"ver:{doc_id}:{revision}")


def load_pages(loader: str, doc_id: str) -> list[dict]:
    return json.loads((CACHE / "md" / loader / f"{doc_id}.json").read_text(encoding="utf-8"))


def context_line(meta: dict, section_path: str) -> str:
    models = ", ".join(meta.get("models") or [])
    head = f"{meta['title']}" + (f" ({models})" if models else "")
    return f"[{head} | {section_path}]" if section_path else f"[{head}]"


def register(doc_id: str, meta: dict, revision: str, status: str, content_hash: str,
             organization_id: uuid.UUID | None) -> tuple[uuid.UUID, uuid.UUID]:
    did, vid = document_uuid(doc_id), version_uuid(doc_id, revision)
    with psycopg.connect(PG_DSN, autocommit=True) as c:
        c.execute(
            "INSERT INTO knowledge.knowledge_documents (id, organization_id, title, manufacturer, equipment_family,"
            " source_uri) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING",
            (did, organization_id, meta["title"], meta.get("manufacturer"), meta.get("equipment_family"),
             meta.get("url")),
        )
        c.execute(
            "INSERT INTO knowledge.knowledge_doc_versions (id, document_id, revision, status, content_hash)"
            " VALUES (%s,%s,%s,%s,%s) ON CONFLICT (id) DO UPDATE SET status=EXCLUDED.status",
            (vid, did, revision, status, content_hash),
        )
    return did, vid


def build_chunks(doc_id: str, pages: list[dict], meta: dict, *, revision: str = "1", status: str = "active",
                 organization_id: uuid.UUID | None | str = "default", chunk_size: int = 1000,
                 overlap: int = 150, repeat_table_header: bool = True) -> list[Document]:
    org = owner_of(doc_id) if organization_id == "default" else organization_id
    file_hash = hashlib.sha256(json.dumps(pages).encode()).hexdigest()
    did, vid = register(doc_id, meta, revision, status, file_hash, org)
    chunks = split_pages(pages, chunk_size, overlap, repeat_table_header=repeat_table_header)
    out = []
    for ch in chunks:
        m = ch.metadata
        content = f"{context_line(meta, m['section_path'])}\n{ch.page_content}"
        out.append(Document(
            page_content=content,
            metadata={
                "organization_id": str(org) if org else None,
                "document_id": str(did), "document_version_id": str(vid),
                "doc_type": meta.get("doc_type", "manual"), "status": status,
                "access_scope": meta.get("access_scope", "internal"), "language": "en",
                "manufacturer": meta.get("manufacturer"), "equipment_family": meta.get("equipment_family"),
                "equipment_model": (meta.get("models") or [None])[0], "revision": revision,
                "title": meta["title"], "section_path": m["section_path"], "page_start": m["page_start"],
                "page_end": m["page_end"], "start_index": m["start_index"], "chunk_index": m["chunk_index"],
                "chunk_type": m["chunk_type"], "embedding_model": EMBEDDING_TAG,
                "content_hash": hashlib.sha256(content.encode()).hexdigest(),
                "corpus_id": doc_id,  # not a column -> lands in langchain_metadata (JSON)
            },
        ))
    return out


def deterministic_ids(chunks: list[Document]) -> list[str]:
    """Content-addressed, per version: same text in the same version -> same id."""
    seen: dict[str, int] = {}
    ids = []
    for c in chunks:
        key = f"{c.metadata['document_version_id']}:{c.metadata['content_hash']}"
        n = seen.get(key, 0)
        seen[key] = n + 1
        ids.append(str(uuid.uuid5(NS, f"{key}:{n}")))
    return ids


def corpus_meta() -> dict[str, dict]:
    return {d["id"]: d for d in corpus_docs()}
