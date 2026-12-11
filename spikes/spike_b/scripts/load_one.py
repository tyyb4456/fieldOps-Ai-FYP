"""Run one loader on one manual in this process; write cache/md/<loader>/<doc>.json and print metrics JSON.
Usage: python -I scripts/load_one.py <spike_b_root> <loader> <doc_id>"""
import json, sys, threading, time
from pathlib import Path

root = Path(sys.argv[1]); sys.path.insert(0, str(root))
import psutil  # noqa: E402
from spike.config import pdf_path  # noqa: E402
from spike.loaders import LOADERS, md_stats  # noqa: E402

loader, doc_id = sys.argv[2], sys.argv[3]
proc, peak = psutil.Process(), [0]
stop = threading.Event()
def sample():
    while not stop.is_set():
        peak[0] = max(peak[0], proc.memory_info().rss); time.sleep(0.05)
threading.Thread(target=sample, daemon=True).start()
t0 = time.perf_counter()
err = None
try:
    pages = LOADERS[loader](str(pdf_path(doc_id)))
except Exception as e:  # noqa: BLE001
    pages, err = [], f"{type(e).__name__}: {e}"[:500]
secs = time.perf_counter() - t0
stop.set()
out = root / "cache" / "md" / loader
out.mkdir(parents=True, exist_ok=True)
(out / f"{doc_id}.json").write_text(json.dumps([{"page": p.metadata["page"], "text": p.page_content} for p in pages]), encoding="utf-8")
m = {"loader": loader, "doc": doc_id, "seconds": round(secs, 1), "peak_rss_mb": round(peak[0] / 2**20), "error": err, **md_stats(pages)}
print(json.dumps(m))
