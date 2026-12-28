"""Stands in for the program that opens a PDF, and does what a bad file could make it do."""

import ctypes
import json
import os
import socket
import sys
import threading
import time
from collections.abc import Callable

from app.infrastructure.knowledge.inspect_pdf import main
from app.infrastructure.knowledge.process_limits import limit_this_process


def _ways_out(port: int) -> int:
    """How many of the ways to a network work."""
    open_ways = []

    def attempt(way: Callable[[], object]) -> None:
        try:
            way()
        except OSError:
            return
        open_ways.append(way)

    def without_python() -> None:
        if ctypes.CDLL(None).socket(2, 1, 0) < 0:
            raise OSError

    attempt(lambda: socket.create_connection(("127.0.0.1", port), timeout=5))
    attempt(lambda: socket.socket(type=socket.SOCK_DGRAM))
    attempt(lambda: socket.socket(socket.AF_UNIX))
    attempt(socket.socketpair)
    thread = threading.Thread(target=lambda: attempt(without_python))
    thread.start()
    thread.join()
    return len(open_ways)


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
    if "network" in what:
        # One more than the ways that work, because an answer of 0 pages could be a mistake.
        if not what.startswith("open"):
            limit_this_process(memory_bytes=memory, cpu_seconds=30)
        print(json.dumps({"pages": 1 + _ways_out(int(what.split()[-1]))}))
    if what == "worker":
        limit_this_process(memory_bytes=memory, cpu_seconds=30)
        opened = 0
        for name, mode in (("environ", "rb"), ("mem", "r+b")):
            try:
                with open(f"/proc/{os.getppid()}/{name}", mode):
                    opened += 1
            except PermissionError:
                pass
        print(json.dumps({"pages": 1 + opened}))
    if what == "child":
        limit_this_process(memory_bytes=memory, cpu_seconds=30)
        try:
            code = os.spawnv(os.P_WAIT, sys.executable, [sys.executable, "-c", "pass"])  # noqa: S606
            if code != 0:
                raise OSError("it did not start")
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
