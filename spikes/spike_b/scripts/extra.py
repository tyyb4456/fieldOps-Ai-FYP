"""Abstention sweep, stricter answer keys, and the effect of repeating table headers."""
import sys; sys.stdout.reconfigure(encoding="utf-8")
import json, pathlib; root = pathlib.Path(sys.argv[1]); sys.path[:0] = [str(root), str(root / "scripts")]
import yaml
from run_eval import ORGS, relevant, summarize
from spike import ingest, store
from spike.embeddings import default_embeddings
from spike.service import KnowledgeRetrievalService, TrustedScope
from spike.splitting import split_pages, structure_stats
out = {"tau": {}, "structure": {}}
for cfg in ("500_75", "1000_0", "1000_150", "1500_200"):
    r = json.loads((root / f"results/eval_pymupdf4llm_{cfg}_codes.json").read_text())
    for t in (0.66, 0.68, 0.69, 0.70, 0.72):
        s = summarize(r, t); out["tau"][f"{cfg}@{t}"] = [s["T1_exact_hit@5"], s["T5_no_answer_empty"], s["T5b_no_answer_empty_or_warned"], s["T6_false_abstain"], s["T2_recall@5"], s["T3_mrr@5"]]
        print(cfg, t, out["tau"][f"{cfg}@{t}"])
for size, ov in ((500, 75), (1000, 0), (1000, 150), (1500, 200)):
    for hdr in (False, True):
        tot = {}
        for d in ingest.corpus_meta():
            p = ingest.load_pages("pymupdf4llm", d)
            if not any(x["text"].strip() for x in p): continue
            for k, v in structure_stats(split_pages(p, size, ov, repeat_table_header=hdr)).items():
                if k not in ("median_chars", "max_chars"): tot[k] = tot.get(k, 0) + v
        out["structure"][f"{size}_{ov}_{'hdr' if hdr else 'nohdr'}"] = tot; print(size, ov, hdr, tot)
STRICT = {"q11": ["Loss of Communication"], "q15": ["208°F", "208�F", "Water High Limit", "Water<br>High"], "q20": ["1800 °F", "1800 �F", "1800 ºF"], "q38": ["Ambient temp. sensor"]}
svc = KnowledgeRetrievalService(store.make_store(default_embeddings())); st = {}
for q in yaml.safe_load((root / "eval/questions.yaml").read_text(encoding="utf-8"))["questions"]:
    if q["id"] in STRICT:
        a = [{"doc": q["answers"][0]["doc"], "keys": STRICT[q["id"]]}]
        ds = svc.search(TrustedScope(organization_id=ORGS[q["org"]]), q["q"])
        st[q["id"]] = next((i + 1 for i, d in enumerate(ds) if relevant(d, a)), None)
out["strict_first_rank"] = st; print("strict keys first rank", st)
(root / "results/extra.json").write_text(json.dumps(out, indent=1))
