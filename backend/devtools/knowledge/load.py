"""Reads one manual in its own process and measures it.

    uv run python -m devtools.knowledge.load <manual>... | all

Keeps the pages in ``knowledge-local/pages``. A manual that is already there is skipped.
"""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

from app.application.knowledge.documents import UnreadableDocumentError

LOCAL = Path(__file__).resolve().parents[2] / "knowledge-local"
MANUALS = Path(__file__).with_name("manuals.json")


def _load(manual: str) -> None:
    from app.infrastructure.knowledge.pdf import PyMuPDFLoader

    process, peak, done = psutil.Process(), [0], threading.Event()

    def watch() -> None:
        while not done.wait(0.05):
            peak[0] = max(peak[0], process.memory_info().rss)

    threading.Thread(target=watch, daemon=True).start()
    started = time.perf_counter()
    result: dict[str, object] = {"manual": manual}
    try:
        pages = PyMuPDFLoader().load(LOCAL / "manuals" / manual / "source.pdf")
        result["pages"] = [{"number": p.number, "text": p.text} for p in pages]
    except UnreadableDocumentError as error:
        result["refused"] = str(error)
    done.set()
    result["seconds"] = round(time.perf_counter() - started, 1)
    result["peak_mb"] = round(peak[0] / 2**20)
    target = LOCAL / "pages" / f"{manual}.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    print({k: len(v) if isinstance(v, list) else v for k, v in result.items()}, flush=True)


def main(names: list[str]) -> None:
    if names[0] == "--one":
        _load(names[1])
        return
    if names == ["all"]:
        names = [m["id"] for m in json.loads(MANUALS.read_text(encoding="utf-8"))]
    for name in names:
        if (LOCAL / "pages" / f"{name}.json").exists():
            continue
        subprocess.run(  # noqa: S603
            [sys.executable, "-m", "devtools.knowledge.load", "--one", name], check=False
        )


if __name__ == "__main__":
    main(sys.argv[1:])
