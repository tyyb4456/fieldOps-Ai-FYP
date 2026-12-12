"""Rebuild the knowledge table from cached loader output with one chunking configuration.
Usage: python -I scripts/build_index.py <root> <loader> <chunk_size> <overlap> [--no-table-header] [--fake]
Embeddings are cached, so rebuilding a configuration already built costs nothing."""

import json
import sys
import time
from pathlib import Path

root = Path(sys.argv[1]); sys.path.insert(0, str(root))
sys.stdout.reconfigure(encoding="utf-8")
from spike import ingest, store  # noqa: E402
from spike.config import CACHE, RESULTS  # noqa: E402
from spike.embeddings import default_embeddings  # noqa: E402
from spike.splitting import structure_stats  # noqa: E402

loader, size, overlap = sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
repeat_header = "--no-table-header" not in sys.argv
if "--fake" in sys.argv:
    from langchain_core.embeddings import DeterministicFakeEmbedding
    emb = DeterministicFakeEmbedding(size=768)
else:
    emb = default_embeddings()

store.create_database()
store.truncate()
s = store.make_store(emb)
meta = ingest.corpus_meta()
summary = {"loader": loader, "chunk_size": size, "overlap": overlap, "repeat_table_header": repeat_header,
           "embedding_model": "fake" if "--fake" in sys.argv else ingest.EMBEDDING_TAG, "docs": {}}
t0 = time.perf_counter()
for doc_id, m in meta.items():
    f = CACHE / "md" / loader / f"{doc_id}.json"
    if not f.exists():
        summary["docs"][doc_id] = "no loader output"
        continue
    pages = ingest.load_pages(loader, doc_id)
    if not any(p["text"].strip() for p in pages):
        summary["docs"][doc_id] = "empty extraction (rejected)"
        continue
    chunks = ingest.build_chunks(doc_id, pages, m, chunk_size=size, overlap=overlap, repeat_table_header=repeat_header)
    s.add_documents(chunks, ids=ingest.deterministic_ids(chunks))
    summary["docs"][doc_id] = structure_stats(chunks)
summary["seconds"] = round(time.perf_counter() - t0, 1)
if hasattr(emb, "texts_sent"):
    summary["embedding"] = {"api_calls": emb.api_calls, "texts_sent": emb.texts_sent, "chars_sent": emb.chars_sent}
tag = f"{loader}_{size}_{overlap}" + ("" if repeat_header else "_nohdr")
(RESULTS / f"index_{tag}.json").write_text(json.dumps(summary, indent=1))
tot = sum(v["chunks"] for v in summary["docs"].values() if isinstance(v, dict))
print(json.dumps({"tag": tag, "chunks": tot, "seconds": summary["seconds"], **summary.get("embedding", {})}))
