"""Compare loaders on the answer pages: is each answer key extracted? Table and heading counts, part numbers
kept on the same table row as their description, and OCR part-number recall on the scanned copy."""
import sys; sys.stdout.reconfigure(encoding="utf-8")
import json, re
from pathlib import Path
import pymupdf, yaml
root = Path(sys.argv[1])
norm = lambda s: re.sub(r"\s+", " ", re.sub(r"[*_`]|<br>", " ", s)).lower()
PART = re.compile(r"\b(?:MS\d{4,}-\d+|\d{5}-\d+|\d{2}R\d{3}-\d+)\b")
qs = {q["id"]: q for q in yaml.safe_load((root / "eval/questions.yaml").read_text(encoding="utf-8"))["questions"]}
pm = {}
def pmu(d, p):
    if d not in pm: pm[d] = {x["page"]: x["text"] for x in json.loads((root / f"cache/md/pymupdf4llm/{d}.json").read_text(encoding="utf-8"))}
    return pm[d][p]
def dl(d, p):
    f = root / f"cache/docling_pages/{d}_{p}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
res = {k: {"key_hits": 0, "chars": 0, "tables": 0, "headings": 0, "missing": []} for k in ("pymupdf4llm", "docling")}
n = 0; secs = []; ocr = []
for d, p, ids in json.loads((root / "results/answer_pages.json").read_text()):
    j = dl(d, p)
    if j is None: continue
    if j["ocr"]:
        truth = set(PART.findall(pymupdf.open(root / "corpus/tm9-4520-260-23p/source.pdf")[p - 1].get_text()))
        got = set(PART.findall(j["text"]))
        ocr.append({"page": p, "truth": len(truth), "found": len(truth & got), "invented": sorted(got - truth)[:5], "seconds": j["seconds"]})
        continue
    secs.append(j["seconds"])
    raw = norm(pymupdf.open(root / "corpus" / d / "source.pdf")[p - 1].get_text())
    texts = {"pymupdf4llm": pmu(d, p), "docling": j["text"]}
    for i in ids:
        for a in qs[i]["answers"]:
            if a["doc"] != d: continue
            keys = [k for k in a["keys"] if norm(k) in raw]
            if not keys: continue
            n += 1
            for L, t in texts.items():
                if any(norm(k) in norm(t) for k in keys): res[L]["key_hits"] += 1
                else: res[L]["missing"].append(f"{i}@{d}:{p}")
    for L, t in texts.items():
        res[L]["chars"] += len(t); res[L]["headings"] += len(re.findall(r"(?m)^#{1,6} ", t))
        res[L]["tables"] += len(re.findall(r"(?m)^\s*\|(?:\s*:?-+:?\s*\|)+\s*$", t))
out = {"pages": len(secs), "answer_checks": n, "docling_sec_per_page": round(sum(secs) / len(secs), 1), **res, "docling_ocr_scanned": ocr}
(root / "results/loader_compare.json").write_text(json.dumps(out, indent=1)); print(json.dumps(out, indent=1))
