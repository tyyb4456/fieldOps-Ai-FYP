import json, re, sys
import sys; sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
root, loader, doc, pat = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
n = int(sys.argv[5]) if len(sys.argv) > 5 else 15
pages = json.loads((root / "cache/md" / loader / f"{doc}.json").read_text(encoding="utf-8"))
hits = 0
for p in pages:
    for ln in p["text"].splitlines():
        if re.search(pat, ln):
            print(f"p{p['page']}: {ln[:220]}"); hits += 1
            if hits >= n: sys.exit()
