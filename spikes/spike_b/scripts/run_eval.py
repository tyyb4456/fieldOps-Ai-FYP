"""Evaluate the current index with eval/questions.yaml.
Usage: python -I scripts/run_eval.py <root> <tag> [--modes hybrid,vector,keyword] [--fts codes|full]
Runs every question with min_similarity=0 and records best_similarity and keyword hits, so the abstention
threshold can be applied afterwards (see summarize())."""

import json
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(root))
sys.stdout.reconfigure(encoding="utf-8")
import yaml  # noqa: E402

from spike import ingest, store  # noqa: E402
from spike.config import RESULTS  # noqa: E402
from spike.embeddings import default_embeddings  # noqa: E402
from spike.service import KnowledgeRetrievalService, TrustedScope  # noqa: E402

ORGS = {"A": ingest.ORG_A, "B": ingest.ORG_B}
K = 5


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*_`]|<br>", " ", s)).lower()


def relevant(doc, answers) -> bool:
    cid = (doc.metadata.get("langchain_metadata") or {}).get("corpus_id") or doc.metadata.get("corpus_id")
    text = norm(doc.page_content)
    return any(cid == a["doc"] and any(norm(k) in text for k in a["keys"]) for a in answers)


def run(tag: str, modes: list[str], fts: str) -> dict:
    qs = yaml.safe_load((root / "eval" / "questions.yaml").read_text(encoding="utf-8"))["questions"]
    svc = KnowledgeRetrievalService(store.make_store(default_embeddings()), min_similarity=0.0, fts_mode=fts)
    out = {"tag": tag, "embedding_model": ingest.EMBEDDING_TAG, "fts_mode": fts, "rows": []}
    for q in qs:
        scope = TrustedScope(organization_id=ORGS[q["org"]])
        for mode in modes:
            docs = svc.search(scope, q["q"], limit=K, mode=mode)
            log = svc.log.entries[-1]
            ranks = [i + 1 for i, d in enumerate(docs) if q.get("answers") and relevant(d, q["answers"])]
            cids = [(d.metadata.get("langchain_metadata") or {}).get("corpus_id") or d.metadata.get("corpus_id")
                    for d in docs]
            orgs = [str(d.metadata.get("organization_id")) for d in docs]
            out["rows"].append({
                "id": q["id"], "kind": q["kind"], "mode": mode, "exact": q.get("exact"),
                "first_rank": ranks[0] if ranks else None, "docs": cids, "orgs": orgs,
                "best_similarity": log["best_similarity"], "keyword_hits": log["keyword_hits"],
                "missing_identifiers": log["missing_identifiers"],
                "foreign_doc": q.get("foreign_doc"), "latency_ms": log["latency_ms"],
            })
    return out


def summarize(res: dict, tau: float, mode: str = "hybrid") -> dict:
    rows = [r for r in res["rows"] if r["mode"] == mode]

    def empty(r):  # what the service would return with min_similarity=tau
        return not r["keyword_hits"] and (r["best_similarity"] or 0) < tau

    ans = [r for r in rows if r["kind"] not in ("no_answer", "foreign")]
    hit = lambda r: r["first_rank"] is not None and not empty(r)  # noqa: E731
    exact = [r for r in ans if r["exact"]]
    sym = [r for r in ans if r["kind"] == "symptom"]
    noans = [r for r in rows if r["kind"] == "no_answer"]
    foreign = [r for r in rows if r["kind"] == "foreign"]
    return {
        "mode": mode, "tau": tau,
        "T1_exact_hit@5": f"{sum(map(hit, exact))}/{len(exact)}",
        "T2_recall@5": round(sum(map(hit, ans)) / len(ans), 3),
        "T3_mrr@5": round(sum(1 / r["first_rank"] for r in ans if hit(r)) / len(ans), 3),
        "T4_symptom_recall@5": round(sum(map(hit, sym)) / len(sym), 3),
        "T5_no_answer_empty": f"{sum(map(empty, noans))}/{len(noans)}",
        "T5b_no_answer_empty_or_warned": f"{sum(empty(r) or bool(r.get('missing_identifiers')) for r in noans)}/{len(noans)}",
        "answerable_wrongly_warned": sum(bool(r.get("missing_identifiers")) for r in ans),
        "T6_false_abstain": f"{sum(map(empty, ans))}/{len(ans)}",
        "foreign_doc_returned": sum(r["foreign_doc"] in r["docs"] for r in foreign),
        "misses": [r["id"] for r in ans if not hit(r)],
        "p50_latency_ms": sorted(r["latency_ms"] for r in rows)[len(rows) // 2],
    }


if __name__ == "__main__":
    tag = sys.argv[2]
    modes = (sys.argv[sys.argv.index("--modes") + 1] if "--modes" in sys.argv else "hybrid,vector,keyword").split(",")
    fts = sys.argv[sys.argv.index("--fts") + 1] if "--fts" in sys.argv else "codes"
    res = run(tag, modes, fts)
    (RESULTS / f"eval_{tag}_{fts}.json").write_text(json.dumps(res, indent=1))
    for m in modes:
        print(json.dumps(summarize(res, 0.0, m)))
