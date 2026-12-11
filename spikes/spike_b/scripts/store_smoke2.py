import sys; from pathlib import Path; sys.path.insert(0, str(Path(sys.argv[1])))
from langchain_core.embeddings import DeterministicFakeEmbedding
from spike import store
s = store.make_store(DeterministicFakeEmbedding(size=768))
kw = lambda q: [d.metadata["section_path"] for d in s.similarity_search("ignored", k=5, hybrid_search_config=store.hybrid_config(fts_query=q, primary_top_k=0))]
print("kw MS35489-8:", kw("MS35489-8")); print("kw E1:", kw("E1")); print("kw vent pipe:", kw("vent pipe"))
shared = store.make_store(DeterministicFakeEmbedding(size=768))
shared.similarity_search("vent pipe slope", k=3)
print("shared config fts_query after one call:", repr(shared._PGVectorStore__vs.hybrid_search_config.fts_query))
