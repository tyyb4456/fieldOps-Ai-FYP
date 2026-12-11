"""Download the public manuals in corpus.yaml into corpus/<id>/source.pdf (untrusted data).

Checks: HTTPS only, PDF magic bytes, size cap. Records sha256 and size into results/corpus_fetch.json.
Never executes anything from the downloaded files.
"""
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 80 * 1024 * 1024


def main() -> int:
    docs = yaml.safe_load((ROOT / "corpus.yaml").read_text(encoding="utf-8"))["documents"]
    out = {}
    for d in [d for d in docs if "derived_from" not in d]:
        dest_dir = ROOT / "corpus" / d["id"]
        dest = dest_dir / "source.pdf"
        if not dest.exists():
            assert d["url"].startswith("https://"), d["id"]
            req = urllib.request.Request(d["url"], headers={"User-Agent": "Mozilla/5.0 (spike-b manual fetch)"})
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    data = r.read(MAX_BYTES + 1)
            except Exception as e:  # noqa: BLE001
                out[d["id"]] = {"error": f"{type(e).__name__}: {e}"}
                print(d["id"], "FAILED", type(e).__name__, e)
                continue
            if len(data) > MAX_BYTES or not data.startswith(b"%PDF"):
                out[d["id"]] = {"error": f"rejected: size={len(data)} magic={data[:8]!r}"}
                print(d["id"], "REJECTED")
                continue
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        data = dest.read_bytes()
        out[d["id"]] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        print(d["id"], "ok", len(data))
    (ROOT / "results" / "corpus_fetch.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
