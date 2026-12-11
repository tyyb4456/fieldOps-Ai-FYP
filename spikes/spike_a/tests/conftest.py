from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
import redis
from langgraph.checkpoint.postgres import PostgresSaver

from spike import db, settings
from spike.proxy import TcpProxy

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "results" / "logs"
REDIS_DB = 15


def _admin_dsn() -> str:
    return settings.dsn(db="fieldops")


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    with psycopg.connect(_admin_dsn(), autocommit=True) as c:
        if not c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (settings.PG_DB,)).fetchone():
            c.execute(f"CREATE DATABASE {settings.PG_DB}")
    with psycopg.connect(settings.DOMAIN_DSN, autocommit=True) as c:
        c.execute((ROOT / "spike" / "schema.sql").read_text())
    # Who creates the checkpointer tables: a deploy step, not app startup, not Alembic
    # (setup() uses CREATE INDEX CONCURRENTLY, which cannot run inside a transaction).
    PostgresSaver(db.checkpoint_pool()).setup()
    LOGS.mkdir(parents=True, exist_ok=True)
    yield
    db.close_pools()


@pytest.fixture(autouse=True)
def clean() -> Iterator[None]:
    with psycopg.connect(settings.DOMAIN_DSN, autocommit=True) as c:
        c.execute(
            "TRUNCATE app.complaints, app.workflows, app.review_requests, app.decisions, "
            "app.information_requests, app.work_orders, app.effects, app.outbox, "
            "app.event_receipts, app.workflow_leases, app.node_runs, app.task_runs, app.faults "
            "CASCADE"
        )
        c.execute("TRUNCATE langgraph.checkpoints, langgraph.checkpoint_blobs, langgraph.checkpoint_writes")
    redis.Redis(db=REDIS_DB).flushdb()
    from spike import executor

    executor.reset_graph()
    yield


# ---------------------------------------------------------------- helpers


def q(sql: str, *args: Any) -> list[dict[str, Any]]:
    with db.tx() as c:
        return c.execute(sql, args).fetchall()


def q1(sql: str, *args: Any) -> Any:
    rows = q(sql, *args)
    return next(iter(rows[0].values())) if rows else None


def wait_until(pred: Callable[[], Any], timeout: float = 30, what: str = "") -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if v := pred():
            return v
        time.sleep(0.1)
    raise AssertionError(f"timed out after {timeout}s waiting for {what or pred}")


def wf_status(workflow_id: Any) -> str:
    return q1("SELECT execution_status FROM workflows WHERE id=%s", workflow_id)


def wait_status(workflow_id: Any, status: str, timeout: float = 30) -> None:
    wait_until(lambda: wf_status(workflow_id) == status, timeout, f"workflow {status}")


def receipts_for(workflow_id: Any) -> list[str]:
    return [
        r["outcome"]
        for r in q("SELECT outcome FROM event_receipts WHERE workflow_id=%s ORDER BY created_at", workflow_id)
    ]


def node_count(workflow_id: Any, node: str) -> int:
    return q1("SELECT count(*) FROM node_runs WHERE workflow_id=%s AND node=%s", workflow_id, node)


def redis_client() -> redis.Redis:
    return redis.Redis(db=REDIS_DB)


def broker_backlog() -> dict[str, int]:
    r = redis_client()
    return {"queued": r.llen("workflow"), "unacked": r.hlen("unacked")}


# ---------------------------------------------------------------- processes


class Procs:
    def __init__(self, test_name: str) -> None:
        self.test_name = test_name
        self.procs: list[subprocess.Popen[bytes]] = []
        self.n = 0

    def _spawn(self, args: list[str], role: str, env: dict[str, str] | None) -> subprocess.Popen[bytes]:
        self.n += 1
        log = open(LOGS / f"{self.test_name}.{role}{self.n}.log", "wb")  # noqa: SIM115
        e = {**os.environ, "PYTHONUNBUFFERED": "1", **(env or {})}
        e.pop("VIRTUAL_ENV", None)
        p = subprocess.Popen(args, cwd=ROOT, env=e, stdout=log, stderr=subprocess.STDOUT)
        self.procs.append(p)
        return p

    def worker(self, env: dict[str, str] | None = None) -> subprocess.Popen[bytes]:
        return self._spawn(
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "spike.celery_app",
                "worker",
                "-P",
                "solo",
                "-Q",
                "workflow",
                "-n",
                f"w{self.n + 1}-{os.getpid()}@%h",
                "-l",
                "INFO",
                "--without-gossip",
                "--without-mingle",
                "--without-heartbeat",
            ],
            "worker",
            env,
        )

    def dispatcher(self, env: dict[str, str] | None = None) -> subprocess.Popen[bytes]:
        return self._spawn([sys.executable, "-m", "spike.dispatcher"], "dispatcher", env)

    def kill(self, p: subprocess.Popen[bytes]) -> None:
        if p.poll() is None:
            p.kill()
        p.wait(timeout=10)

    def kill_all(self) -> None:
        for p in self.procs:
            self.kill(p)
        self.procs.clear()

    def alive(self) -> list[subprocess.Popen[bytes]]:
        return [p for p in self.procs if p.poll() is None]


@pytest.fixture
def procs(request: pytest.FixtureRequest) -> Iterator[Procs]:
    p = Procs(request.node.name.replace("[", "_").replace("]", ""))
    yield p
    p.kill_all()


@pytest.fixture
def stack(procs: Procs) -> Procs:
    """One dispatcher and one worker, direct connections."""
    procs.dispatcher()
    procs.worker()
    return procs


@pytest.fixture
def proxy_factory() -> Iterator[Callable[[str, int], TcpProxy]]:
    made: list[TcpProxy] = []

    def make(host: str, port: int) -> TcpProxy:
        p = TcpProxy(host, port)
        made.append(p)
        return p

    yield make
    for p in made:
        p.close()
