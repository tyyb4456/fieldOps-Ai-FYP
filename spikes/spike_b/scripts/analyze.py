"""Targets T1-T6 per configuration and mode, plus an abstention-threshold sweep.
Usage: python -I scripts/analyze.py <root> [tau]"""
import sys; sys.stdout.reconfigure(encoding="utf-8")
import json
from pathlib import Path
root = Path(sys.argv[1]); sys.path.insert(0, str(root)); sys.path.insert(0, str(root / "scripts"))
from run_eval import summarize
tau = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
out = {}
for f in sorted((root / "results").glob("eval_*.json")):
    r = json.loads(f.read_text())
    modes = sorted({x["mode"] for x in r["rows"]})
    out[f.stem] = {m: summarize(r, tau, m) for m in modes}
    for m in modes: print(f.stem, json.dumps(out[f.stem][m]))
    rows = [x for x in r["rows"] if x["mode"] == "hybrid"]
    na = sorted((round(x["best_similarity"], 3), x["keyword_hits"], x["id"]) for x in rows if x["kind"] == "no_answer")
    an = sorted((round(x["best_similarity"], 3), x["keyword_hits"], x["id"]) for x in rows if x["kind"] not in ("no_answer", "foreign"))
    print("  no_answer sims:", na); print("  lowest answerable sims:", an[:8])
    for t in [x / 100 for x in range(50, 86, 3)]:
        s = summarize(r, t, "hybrid"); print("  tau", t, s["T5_no_answer_empty"], s["T6_false_abstain"], s["T2_recall@5"])
(root / "results/summary.json").write_text(json.dumps({"tau": tau, **out}, indent=1))
