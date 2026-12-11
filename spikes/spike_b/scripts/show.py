import json, sys
import sys; sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
root, loader, doc = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
pages = json.loads((root / "cache/md" / loader / f"{doc}.json").read_text(encoding="utf-8"))
for a in sys.argv[4].split(","):
    p = pages[int(a) - 1]; print(f"--- page {p['page']}"); print(p["text"][: int(sys.argv[5]) if len(sys.argv) > 5 else 2000])
