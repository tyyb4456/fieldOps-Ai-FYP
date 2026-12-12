"""Item 5: does a reranker measurably help? Hybrid top 20 from the live index (pymupdf4llm 1000/150), reranked to 5
through ContextualCompressionRetriever-compatible CrossEncoderReranker with a local ms-marco MiniLM cross-encoder."""
import sys; sys.stdout.reconfigure(encoding="utf-8")
import json, time, pathlib; root = pathlib.Path(sys.argv[1]); sys.path[:0] = [str(root), str(root / "scripts")]
import yaml
from langchain_classic.retrievers.document_compressors import CrossEncoderReranker
from langchain_classic.retrievers.document_compressors.cross_encoder import BaseCrossEncoder
from sentence_transformers import CrossEncoder
from run_eval import ORGS, relevant
from spike import service as S, store
from spike.embeddings import default_embeddings
class CE(BaseCrossEncoder):
    m = CrossEncoder("cross-encoder/ms-marco-MiniLM-L6-v2", device="cpu", max_length=512)
    def score(self, pairs): return self.m.predict(pairs, batch_size=20).tolist()
S.MAX_LIMIT = 20  # offline experiment only
svc = S.KnowledgeRetrievalService(store.make_store(default_embeddings()), primary_top_k=40, secondary_top_k=40)
rr = CrossEncoderReranker(model=CE(), top_n=5); rows = []
for q in yaml.safe_load((root / "eval/questions.yaml").read_text(encoding="utf-8"))["questions"]:
    if not q.get("answers"): continue
    docs = list(svc.search(S.TrustedScope(organization_id=ORGS[q["org"]]), q["q"], limit=20))
    f = lambda ds: next((i + 1 for i, d in enumerate(ds) if relevant(d, q["answers"])), None)
    t = time.perf_counter(); out = rr.compress_documents(docs, q["q"])
    rows.append({"id": q["id"], "exact": q.get("exact"), "top20": f(docs), "base5": f(docs[:5]), "rerank5": f(out), "ms": round((time.perf_counter() - t) * 1000)})
n = len(rows); ex = [r for r in rows if r["exact"]]
m = lambda k, R: {"recall@5": round(sum(bool(r[k]) for r in R) / len(R), 3), "mrr": round(sum(1 / r[k] for r in R if r[k]) / len(R), 3)}
res = {"base": m("base5", rows), "rerank": m("rerank5", rows), "recall@20": m("top20", rows)["recall@5"], "exact_base": m("base5", ex), "exact_rerank": m("rerank5", ex),
       "lost_by_rerank": [r["id"] for r in rows if r["base5"] and not r["rerank5"]], "won": [r["id"] for r in rows if r["rerank5"] and not r["base5"]],
       "p50_ms": sorted(r["ms"] for r in rows)[n // 2], "rows": rows}
(root / "results/rerank.json").write_text(json.dumps(res, indent=1)); print(json.dumps({k: v for k, v in res.items() if k != "rows"}))
