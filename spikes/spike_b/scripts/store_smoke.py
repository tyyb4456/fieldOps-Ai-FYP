import sys, uuid
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1])))
from langchain_core.embeddings import DeterministicFakeEmbedding
from spike import store, ingest
store.create_database(reset=True)
meta = {"title": "Smoke manual", "manufacturer": "acme", "equipment_family": "pump", "models": ["X1"], "doc_type": "manual"}
pages = [{"page": 1, "text": "# Alarms\n\n## Code 51\n\nDisplay shows E1. Part number MS35489-8 is the gasket.\n\n| Code | Meaning |\n|---|---|\n| E1 | Blocked motor |\n| E2 | Undervoltage |"},
         {"page": 2, "text": "# Venting\n\nSlope the vent pipe 1/4 inch per foot toward the boiler."}]
for org in (ingest.ORG_A, None):
    chunks = ingest.build_chunks(f"smoke-{org}", pages, meta, organization_id=org, chunk_size=200, overlap=0)
    s = store.make_store(DeterministicFakeEmbedding(size=768))
    s.add_documents(chunks, ids=ingest.deterministic_ids(chunks))
s = store.make_store(DeterministicFakeEmbedding(size=768))
f_a = {"$or": [{"organization_id": {"$eq": str(ingest.ORG_A)}}, {"organization_id": {"$exists": False}}]}
f_b = {"$or": [{"organization_id": {"$eq": str(ingest.ORG_B)}}, {"organization_id": {"$exists": False}}]}
for name, f in [("orgA", f_a), ("orgB", f_b)]:
    r = s.similarity_search("blocked motor", k=10, filter=f, fts_query="MS35489-8")
    print(name, len(r), sorted({d.metadata["organization_id"] for d in r}, key=str), [d.metadata["page_start"] for d in r][:6])
kw = s.similarity_search("x", k=10, filter=f_a, fts_query="MS35489-8", hybrid_search_config=store.hybrid_config(primary_top_k=0))
print("keyword-only hits:", [(d.metadata["section_path"]) for d in kw])
print("sample content:", repr(kw[0].page_content[:160]))
print("json meta:", kw[0].metadata.get("corpus_id"))
