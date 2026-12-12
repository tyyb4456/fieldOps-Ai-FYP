"""Docling on selected pages only (this laptop cannot run it on the whole corpus): the pages that hold the answers
to eval questions (found in the raw PDF text layer, so neutral between loaders) and, with OCR, parts-list pages of
the scanned copy. Saves cache/docling_pages/<doc>_<page>.json after every page."""
import sys; sys.stdout.reconfigure(encoding="utf-8")
import json, re, time
from pathlib import Path
root = Path(sys.argv[1]); sys.path.insert(0, str(root))
import psutil, pymupdf, yaml
from spike.loaders import _docling_converter

norm = lambda s: re.sub(r"\s+", " ", re.sub(r"[*_`]|<br>", " ", s)).lower()
qs = yaml.safe_load((root / "eval/questions.yaml").read_text(encoding="utf-8"))["questions"]
raw, want = {}, {}
for q in qs:
    for a in q.get("answers", []):
        d = a["doc"]
        if d not in raw:
            raw[d] = [norm(p.get_text()) for p in pymupdf.open(root / "corpus" / d / "source.pdf")]
        hits = [i + 1 for i, t in enumerate(raw[d]) if i >= 5 and any(norm(k) in t for k in a["keys"])][:2]
        for h in hits: want.setdefault((d, h), []).append(q["id"])
        if not hits: print("no raw page for", q["id"], d)
jobs = [(d, p, False) for d, p in sorted(want)] + [("tm9-4520-260-23p-scanned", p, True) for p in (11, 13, 17, 19, 25)]
(root / "results/answer_pages.json").write_text(json.dumps([[d, p, want.get((d, p))] for d, p, _ in jobs], indent=0))
out = root / "cache/docling_pages"; out.mkdir(parents=True, exist_ok=True)
conv = {}
print("jobs", len(jobs), flush=True)
for d, p, ocr in jobs:
    f = out / f"{d}_{p}.json"
    if f.exists(): continue
    if ocr not in conv: conv.clear(); conv[ocr] = _docling_converter(ocr)
    t = time.perf_counter()
    doc = conv[ocr].convert(str(root / "corpus" / d / "source.pdf"), page_range=(p, p)).document
    md = doc.export_to_markdown()
    f.write_text(json.dumps({"doc": d, "page": p, "ocr": ocr, "seconds": round(time.perf_counter() - t, 1),
        "rss_mb": round(psutil.Process().memory_info().peak_wset / 2**20), "text": md}), encoding="utf-8")
    print(d, p, round(time.perf_counter() - t, 1), "s", len(md), flush=True)
print("DONE")
