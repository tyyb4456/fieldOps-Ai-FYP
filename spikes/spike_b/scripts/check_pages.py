"""Page-number check: for each loader page, which real PDF page shares the most words? Reports mismatches."""
import sys; sys.stdout.reconfigure(encoding="utf-8")
import json, re
from pathlib import Path
import pymupdf
root, loader = Path(sys.argv[1]), sys.argv[2]
W = lambda t: set(re.findall(r"[a-z0-9]{4,}", t.lower()))
for f in sorted((root / "cache/md" / loader).glob("*.json")):
    src = f.stem.replace("-scanned", "")
    pdf = [W(p.get_text()) for p in pymupdf.open(root / "corpus" / src / "source.pdf")]
    pages = json.loads(f.read_text(encoding="utf-8")); ok = bad = 0; ex = []
    for p in pages:
        w = W(p["text"])
        if len(w) < 15: continue
        n = p["page"] - 1
        sc = [len(w & q) / (len(w | q) or 1) for q in pdf]
        best = max(range(len(sc)), key=sc.__getitem__)
        if best == n or (n < len(sc) and sc[best] - sc[n] < 0.1): ok += 1
        else: bad += 1; ex.append((p["page"], best + 1))
    print(json.dumps({"loader": loader, "doc": f.stem, "pdf_pages": len(pdf), "loader_pages": len(pages), "page_ok": ok, "page_wrong": bad, "examples(loader,real)": ex[:4]}))
