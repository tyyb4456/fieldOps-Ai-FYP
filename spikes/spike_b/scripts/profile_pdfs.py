"""Page count, text-layer coverage and image-only pages per manual (to find scanned PDFs)."""
import json, sys
from pathlib import Path
import pymupdf
ROOT = Path(sys.argv[1])
out = {}
for d in sorted((ROOT / "corpus").iterdir()):
    doc = pymupdf.open(d / "source.pdf")
    chars = [len(p.get_text("text").strip()) for p in doc]
    imgonly = sum(1 for p, c in zip(doc, chars) if c < 30 and p.get_images())
    out[d.name] = {"pages": doc.page_count, "empty_text_pages": sum(c < 30 for c in chars),
                   "image_only_pages": imgonly, "avg_chars": round(sum(chars) / max(1, doc.page_count)),
                   "title_meta": (doc.metadata or {}).get("title", "")[:60]}
    print(d.name, out[d.name])
(ROOT / "results" / "pdf_profile.json").write_text(json.dumps(out, indent=2))
