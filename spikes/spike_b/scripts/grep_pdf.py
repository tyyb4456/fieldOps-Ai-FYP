import sys; sys.stdout.reconfigure(encoding="utf-8")
import re, pymupdf
from pathlib import Path
root, doc, pat, n = Path(sys.argv[1]), sys.argv[2], sys.argv[3], int(sys.argv[4])
d = pymupdf.open(root / "corpus" / doc / "source.pdf"); hits = 0
for i, p in enumerate(d):
    for ln in p.get_text().splitlines():
        if re.search(pat, ln):
            print(f"p{i+1}: {ln[:200]}"); hits += 1
            if hits >= n: sys.exit()
