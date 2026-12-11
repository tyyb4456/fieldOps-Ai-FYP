"""Item 4: re-indexing. (a) LangChain index() + SQLRecordManager on PGVectorStore; (b) deterministic chunk IDs.
Counts texts sent to the embedding model and stale chunks left searchable."""

import psycopg
import pytest
from langchain_classic.indexes import SQLRecordManager
from langchain_core.indexing import index

from spike import ingest, store
from spike.config import DB_NAME, PG_DSN
from tests.conftest import ORG_A, BagOfWords

V1 = ("# Pump\n\n## Install\n\nMount the pump with the shaft horizontal. Torque the flange bolts to 25 ft-lb.\n\n"
      "## Alarms\n\nE1 means blocked motor. Remove the pump head.\n\n## Parts\n\nImpeller kit part PX-100.\n\n"
      "## Warranty\n\nTwo years from installation.")
V1_EDITED = V1.replace("Torque the flange bolts to 25 ft-lb.", "Torque the flange bolts to 30 ft-lb.")


def chunks_for(doc_id, md, revision="1"):
    return ingest.build_chunks(doc_id, [{"page": 1, "text": md}], {"title": doc_id, "models": ["P1"]},
                               revision=revision, organization_id=ORG_A, chunk_size=120, overlap=0)


def rows(version_id) -> list[str]:
    with psycopg.connect(PG_DSN) as c:
        return [r[0] for r in c.execute("SELECT content FROM knowledge.knowledge_chunks WHERE document_version_id=%s",
                                        (version_id,))]


@pytest.fixture()
def fresh(corpus):
    emb = BagOfWords()
    return emb, store.make_store(emb)


def record_manager(ns: str) -> SQLRecordManager:
    rm = SQLRecordManager(ns, db_url=f"postgresql+psycopg://fieldops:fieldops@localhost:5432/{DB_NAME}",
                          engine_kwargs={"connect_args": {"options": "-c search_path=knowledge"}})
    rm.create_schema()
    return rm


def test_record_manager_incremental_and_scoped_full(fresh):
    emb, s = fresh
    rm = record_manager("knowledge_chunks/test-rm")
    c1 = chunks_for("rm-doc", V1)
    vid = c1[0].metadata["document_version_id"]
    r1 = index(c1, rm, s, cleanup="scoped_full", source_id_key="document_version_id", key_encoder="sha1")
    assert r1["num_added"] == len(c1) and emb.texts == len(c1)

    emb.texts = 0
    r2 = index(chunks_for("rm-doc", V1), rm, s, cleanup="scoped_full", source_id_key="document_version_id",
               key_encoder="sha1")
    assert (r2["num_added"], r2["num_skipped"], emb.texts) == (0, len(c1), 0)  # T10: unchanged -> no embedding

    emb.texts = 0
    c3 = chunks_for("rm-doc", V1_EDITED)
    r3 = index(c3, rm, s, cleanup="scoped_full", source_id_key="document_version_id", key_encoder="sha1")
    assert r3["num_added"] == 1 and r3["num_deleted"] == 1 and emb.texts == 1  # T11: only the changed chunk
    contents = rows(vid)
    assert len(contents) == len(c3)
    assert not any("25 ft-lb" in t for t in contents) and any("30 ft-lb" in t for t in contents)
    with psycopg.connect(PG_DSN) as c:
        assert c.execute("SELECT to_regclass('knowledge.upsertion_record')").fetchone()[0] is not None


def test_record_manager_sha256_ids_do_not_fit_a_uuid_id_column(fresh):
    """index() uses the hash as the document id. sha1 gives a UUID (uuid5); sha256 gives a hex string, which a
    uuid id column rejects. Recorded so the table design (uuid vs text id) is chosen knowingly."""
    _, s = fresh
    rm = record_manager("knowledge_chunks/test-sha256")
    with pytest.raises(Exception):
        index(chunks_for("rm-sha256", V1), rm, s, cleanup="scoped_full", source_id_key="document_version_id",
              key_encoder="sha256")


def test_record_manager_new_version_is_a_new_scope(fresh):
    """A new revision has a new document_version_id: scoped_full keyed by version does not delete the old
    version's chunks. Supersede/revoke must delete (or filter) the old version explicitly."""
    emb, s = fresh
    rm = record_manager("knowledge_chunks/test-versions")
    c1 = chunks_for("rm-ver", V1, revision="1")
    index(c1, rm, s, cleanup="scoped_full", source_id_key="document_version_id", key_encoder="sha1")
    emb.texts = 0
    c2 = chunks_for("rm-ver", V1_EDITED, revision="2")
    r = index(c2, rm, s, cleanup="scoped_full", source_id_key="document_version_id", key_encoder="sha1")
    assert r["num_added"] == len(c2) and r["num_deleted"] == 0 and emb.texts == len(c2)
    assert rows(c1[0].metadata["document_version_id"])  # old version still there until we remove it
    s.delete(filter={"document_version_id": {"$eq": c1[0].metadata["document_version_id"]}})
    assert not rows(c1[0].metadata["document_version_id"])


def test_deterministic_ids_upsert(fresh):
    """Fallback without a record manager: content-addressed ids per version + add only missing ids + delete the
    rest of the version. add_documents alone re-embeds every chunk on every run."""
    emb, s = fresh
    c1 = chunks_for("det-doc", V1)
    vid = c1[0].metadata["document_version_id"]
    s.add_documents(c1, ids=ingest.deterministic_ids(c1))
    emb.texts = 0
    s.add_documents(c1, ids=ingest.deterministic_ids(c1))  # naive re-run: upsert, but embeds everything again
    assert emb.texts == len(c1) and len(rows(vid)) == len(c1)

    emb.texts = 0
    c3 = chunks_for("det-doc", V1_EDITED)
    ids3 = ingest.deterministic_ids(c3)
    existing = {d.id for d in s.get_by_ids(ids3)}
    new = [(c, i) for c, i in zip(c3, ids3) if i not in existing]
    s.add_documents([c for c, _ in new], ids=[i for _, i in new])
    s.delete(filter={"$and": [{"document_version_id": {"$eq": vid}}, {"id": {"$nin": ids3}}]})
    assert emb.texts == 1
    contents = rows(vid)
    assert len(contents) == len(c3) and not any("25 ft-lb" in t for t in contents)


def sha256_uuid(doc) -> str:
    """key_encoder callable: sha256 over content + metadata, formatted as a UUID for the uuid id column."""
    import hashlib
    import json
    import uuid

    h = hashlib.sha256((doc.page_content + json.dumps(doc.metadata, sort_keys=True, default=str)).encode())
    return str(uuid.UUID(h.hexdigest()[:32]))


def test_record_manager_with_sha256_uuid_key_encoder(fresh):
    emb, s = fresh
    rm = record_manager("knowledge_chunks/test-sha256-uuid")
    c1 = chunks_for("rm-sha256u", V1)
    r1 = index(c1, rm, s, cleanup="scoped_full", source_id_key="document_version_id", key_encoder=sha256_uuid)
    emb.texts = 0
    r2 = index(chunks_for("rm-sha256u", V1), rm, s, cleanup="scoped_full", source_id_key="document_version_id",
               key_encoder=sha256_uuid)
    assert r1["num_added"] == len(c1) and r2["num_skipped"] == len(c1) and emb.texts == 0
