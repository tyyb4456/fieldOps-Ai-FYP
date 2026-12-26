"""Stands in for the program that opens a PDF, and does what a bad file could make it do."""

import json
import os
import sys
import time

from app.infrastructure.knowledge.inspect_pdf import main
from app.infrastructure.knowledge.process_limits import limit_this_process


def _misbehave(what: str, memory: int) -> None:
    if what == "sleep":
        time.sleep(60)
    if what == "crash":
        os._exit(3)
    if what == "talk":
        print("not an answer")
    if what == "secret":
        # Any name of a setting that reached it would make this a valid answer.
        print('{"pages": 1}' if "DATABASE_URL" in os.environ else "")
    answers = {
        "other pages": [[2, "text"]],
        "no text": [[1, None]],
        "too long": [[1, "x" * 30_001]],
        "odd signs": [[1, "a\0\ud800b"]],
    }
    if what in answers:
        print(json.dumps({"pages": answers[what]}))
    if what == "memory":
        limit_this_process(memory_bytes=memory, cpu_seconds=30)
        try:
            bytearray(memory)
        except MemoryError:
            print('{"problem": "limit_reached"}')
        else:
            print('{"pages": 1}')
    if what == "child":
        limit_this_process(memory_bytes=memory, cpu_seconds=30)
        try:
            os.spawnv(os.P_WAIT, sys.executable, [sys.executable, "-c", "pass"])  # noqa: S606
        except OSError:
            print('{"problem": "reading_failed"}')
        else:
            print('{"pages": 1}')


if __name__ == "__main__":
    path = sys.argv[1]
    with open(path, encoding="latin-1") as file:
        what = file.read()
    if what.startswith("%PDF"):
        main(sys.argv[1:])
    else:
        _misbehave(what, int(sys.argv[3]))
