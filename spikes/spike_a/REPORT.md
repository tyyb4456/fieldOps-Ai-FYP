# Spike A report — sleep-and-wake loop

- **Phase:** Doc 12 Phase 0.5, Spike A
- **Branch:** `spike/a-sleep-wake`
- **Date:** 2026-12-11
- **Code:** `spikes/spike_a/` (throwaway, own uv project, not imported by `backend/`)
- **Verdict:** **Gate A passes, with adjustments.** The loop works as designed. Five changes to the
  docs are needed (§6), none of which changes the architecture. Draft ADR: `.docs/adr/0002-gate-0-5-spike-a-workflow-loop.md`.

## 1. What was built

```
use case (one tx: business row + outbox row)
   → outbox table → dispatcher (claim lease + SKIP LOCKED, publish, mark dispatched)
   → Redis → Celery worker (solo pool, acks_late) → executor → LangGraph + PostgresSaver
```

The graph has the real shape: `load_context → verify_review (fake LLM summary) → await_decision
(interrupt) → load_decision → route`. Approve → `create_work_order` → `prepare_assignment_review`
→ `await_assignment` (interrupt) → three rejections → `manual_assignment`. Reject →
`notify_outcome` → end. Request changes → `await_information` (interrupt) → `verify_review` with
review version + 1.

**Executor (one event):** dedupe on `event_receipts` → take the workflow lock → read the checkpoint
→ choose one:

| Checkpoint state | Action | Receipt |
|---|---|---|
| empty, event is the start event | `invoke(initial input)` | `started` |
| `next` set, no pending interrupt (a run died mid-way) | `invoke(None)`: continue from the last checkpoint | `recovered` |
| pending interrupt whose `wake_key` equals the event's | `invoke(Command(resume={"event_id": ...}))` | `resumed` |
| anything else | nothing | `ignored_stale` / `ignored_not_started` |

Every interrupt carries a `wake_key` (`review:<id>` or `info:<id>`). The resume payload holds
only the event id; nodes read the decision from the database.

## 2. Results — scenarios 1 to 13

All run as pytest tests (`uv run pytest`) against the Phase 0 Docker Postgres and Redis, with
real worker and dispatcher subprocesses killed by the tests. Gate run: **the full suite three
times in a row** — see §2.1.

| # | Scenario | Test | Result | How it was forced |
|---|---|---|---|---|
| 1 | Waiting is free | `test_s01_*` | ✅ | While waiting: no `running` task, Redis queue and `unacked` empty. Killed every process, committed the decision with nothing running, started fresh processes: workflow woke. |
| 2 | Atomic commit | `test_s02_*` | ✅ | Exception inside the decision transaction → 0 decisions, 0 outbox rows. Commit → exactly 1. 8 concurrent submits → 1 wins. |
| 3 | Duplicate resume event | `test_s03_*` | ✅ | Same message published 3× to 2 workers; outbox row reset to pending after completion. One `resumed`, rest `duplicate`; `create_work_order` ran once. |
| 4 | Race | `test_s04_*` | ✅ | 6 threads with a barrier and a 1 s sleep inside the critical section; and 2 worker processes on one event. Both lock types: exactly one run. **Control without a lock: LangGraph ran both resumes** — the lock is needed. |
| 5 | Worker killed mid-node | `test_s05_*` | ✅ | `os._exit` right after the work order commit, before the checkpoint. Replacement worker: `recovered`, node re-ran once, use case kept 1 work order. Both lock types. |
| 6 | Redis down at commit | `test_s06_*` | ✅ | TCP proxy between dispatcher and Redis cut. Decision commit unaffected (< 1 s); outbox row stayed `pending` with `last_error` and growing `attempt_count`; sent after restore. |
| 7 | Dispatcher crash after publish | `test_s07_*` | ✅ | `os._exit` after `send_task`, before marking. Restarted dispatcher re-claimed after the claim lease, published again: `duplicate`, one effect. |
| 8 | Interrupt re-run | `test_s08_*` | ✅ | `await_decision` ran twice (once on resume), earlier nodes once. Forged `Command(resume={"decision": "approved"})`: with no decision the graph waits again; with a `rejected` row the graph rejects. |
| 9 | Stale decision | `test_s09_*` | ✅ | Decision on v1 after v2 opened → `StaleDecision`. Replayed wake event for v1 while waiting on v2 → `ignored_stale`, graph untouched. |
| 10 | Information-request loop | `test_s10_*` | ✅ | Request changes → answer → v2 → approve; and two rounds then reject. |
| 11 | Rejection cap | `test_s11_*` | ✅ | Full process restart before each of 3 rejections. Counter 3 read back from the checkpoint, matches the database; manual review opened, no 4th auto attempt. |
| 12 | Checkpointer unavailable | `test_s12_*` | ✅ | Worker's checkpointer connections routed through a proxy, cut mid-node and when the event arrived. Run failed with `PoolTimeout` (transient), retried with backoff, resumed from the last good checkpoint. No false progress, 1 work order. |
| 13 | Wake time | `test_s13_*` | ℹ️ | See §2.2. |
| +14 | Decision before the interrupt | `test_s14_*` | ✅ after fix | **Found in the spike.** See §4.1. |

### 2.1 Gate runs

Full suite, three times back to back (`results/gate_runs.txt`), Windows 10, Docker Desktop:

| Run | Result | Time |
|---|---|---|
| 1 | 38 passed, 1 skipped | 5 min 35 s |
| 2 | 38 passed, 1 skipped | 5 min 38 s |
| 3 | 38 passed, 1 skipped | 5 min 43 s |
| Real Redis container restart (`SPIKE_DOCKER=1`) | 1 passed | 15 s |

The skip is the opt-in Docker restart test, run separately in the last row. No flaky
failures in the gate runs. During development, four tests failed on timing races in
the *tests* (status set before the receipt); each was fixed to wait on the event receipt.

### 2.2 Measurements (information, not pass/fail)

**Wake time** (20 workflows, one at a time, 2 workers, dispatcher poll 0.2 s; `results/wake_time.json`):

| From decision commit to | p50 | p95 | max |
|---|---|---|---|
| outbox row dispatched | 109 ms | 227 ms | 252 ms |
| Celery task started | 106 ms | 225 ms | 250 ms |
| `load_decision` node running | 305 ms | 453 ms | 561 ms |

Most of the first 100 ms is the poll interval; ~200 ms is inside the task (lock, `get_state`,
re-running the await node). LISTEN/NOTIFY could remove the poll delay if it ever matters.

**Recovery after a worker is killed mid-node** (`results/worker_kill_recovery.json`):
lease 8.9–9.1 s, advisory 8.9–9.1 s over 3 runs each, set by the 8 s `visibility_timeout`.

**Lock takeover after the holder is killed** (`results/lock_takeover.json`):
lease 6.08 s (TTL 6 s), advisory 0.03 s.

## 3. Pinned versions

| Package | Version | Notes |
|---|---|---|
| Python | 3.12 | |
| langgraph | 1.3.2 | |
| langgraph-checkpoint | 4.3.2 | |
| langgraph-checkpoint-postgres | 3.3.0 | `PostgresSaver` (sync); checkpoint migrations at v9 |
| langchain-core | 1.9.4 | `FakeListChatModel` only |
| psycopg / psycopg-binary | 3.3.10 | |
| psycopg-pool | 3.3.4 | |
| celery | 5.7.0 | |
| kombu | 5.7.0 | Redis transport |
| redis (py) | 8.2.0 | |
| PostgreSQL | 17.11 (pgvector/pgvector:pg17) | |
| Redis server | 7.4.12 | |

Full lock: `spikes/spike_a/uv.lock`.

## 4. What failed or surprised, and the fix

### 4.1 A decision can arrive before the graph is waiting for it (design gap, fixed)

`CreateComplaint` creates review v1 in its own transaction, so an admin can decide before
`ComplaintCreated` is processed. Then `ReviewDecided` finds no matching interrupt and is ignored,
and the graph later interrupts and **waits forever**. The same gap exists at every interrupt
whose request row is written before the interrupt checkpoint.

**Fix:** an await node checks the database first and only calls `interrupt()` if there is
nothing to read yet. Proven: `test_s14` fails without the check (0 work orders) and passes with it.

### 4.2 `invoke()` defaults to `durability="async"`

Checkpoints are then written in the background. Every workflow run must pass
`durability="sync"` so a killed worker cannot lose a step that already had side effects.

### 4.3 Redelivery after a worker dies depends on three Redis-transport settings

With `acks_late`, a dead worker's message stays in Redis `unacked`. It comes back only when
(a) it is older than `visibility_timeout` (**default 1 hour**), and (b) some consumer runs
kombu's restore scan, which by default runs every `unacked_restore_interval × unacked_restore_throttle`
= **10 s × 10 ≈ 100 s**. And (c) on Windows, Celery disables its event loop, so **workers never
run the restore while idle**. The spike's dispatcher runs `restore_visible()` every second
(Redis-mutexed). Recovery after a kill was then ≈ visibility timeout (8 s in tests).

Production workers run on Linux with the event loop, so (c) is a dev issue. But correctness
must not rest on broker redelivery alone (Doc 08 §10.2). Recommendation for Phase 7: a
**workflow reconciler** (maintenance queue) that finds runs whose lease expired while the
checkpoint has `next` set, and writes a `WorkflowRecover` outbox event (the executor's
`recovered` path already handles it). Not built in the spike.

`visibility_timeout` must be larger than the workflow task's hard time limit. Otherwise a task
that is still running is redelivered; the lock makes that safe (`LockBusy` → retry → `duplicate`),
but it costs work.

### 4.4 Renaming a node strands waiting threads silently

If the node a thread is waiting in is renamed or removed, resume raises **no error**: the
thread ends with `next=()` and looks completed (`test_facts.py`). Adding an optional state field
is safe (the old checkpoint simply lacks it, so nodes must use `.get()`); a new field read with
`s["x"]` raises `KeyError`.

**Rule:** store a `graph_version` on the workflow row; never rename or remove a node that a
thread can wait in; for a breaking change, keep the old graph version until its threads finish,
or migrate explicitly (Doc 06 §14 "graph state version mismatch").

### 4.5 Checkpointer setup cannot go into an Alembic migration transaction

`PostgresSaver.setup()` runs `CREATE INDEX CONCURRENTLY`, which fails inside a transaction
(`test_setup_cannot_run_inside_a_transaction`). The saver uses unqualified table names, so the
dedicated schema comes from `search_path` on the checkpointer pool. `setup()` is idempotent.

**Decision:** Alembic creates the `langgraph` schema and grants; a deploy step (same job that runs
`alembic upgrade`) then calls `PostgresSaver.setup()` with an autocommit connection whose
`search_path` is `langgraph`. Alembic autogenerate must ignore the `langgraph` schema. The app
never calls `setup()` at startup.

### 4.6 Smaller findings

- **Executor must handle "died mid-run".** After a crash the checkpoint has `next` set and no
  pending interrupt, so the redelivered event matches nothing. The executor continues with
  `invoke(None)` (`recovered`). Without this branch the workflow is stuck.
- **A dead worker leaves `task_runs` in `running`.** Operations need a stale-run sweep;
  workflow status alone is not enough.
- **Dispatcher publishing:** `send_task(..., retry=False)` with `broker_connection_timeout=2`
  fails fast when Redis is down; the outbox row is the retry. `task_id = event_id`.
- **Pool:** checkpointer pool needs `autocommit=True, prepare_threshold=0, row_factory=dict_row`
  and `check=ConnectionPool.check_connection`, so broken connections are dropped after an outage.
- **Environment (this machine):** a native Windows Redis 3.2 service listens on `127.0.0.1:6379`,
  while Docker's Redis 7.4 answers on `localhost`/`::1`. `redis://localhost:6379` works only because
  IPv6 is tried first. Worth a README warning (or a different host port in Compose).

## 5. Lock decision: database lease

Both were built (`spike/locks.py`) and both passed scenarios 4 and 5.

| | Database lease (row + TTL + heartbeat + token) | Advisory lock (session, own connection) |
|---|---|---|
| Correct under race (s4) | ✅ | ✅ |
| Correct after kill (s5) | ✅ | ✅ |
| Takeover after holder killed | ≈ TTL (6 s in tests) | ≈ immediate (0.02 s) |
| Matters in practice? | Little: redelivery already waits for `visibility_timeout` | — |
| Connection cost | none held | one dedicated connection per running workflow |
| PgBouncer transaction mode / managed poolers | works | breaks (session state) |
| Observability | who holds it, since when, takeover count | `pg_locks` only, no owner name |
| Fencing token for "zombie" workers | yes (`token` increments on takeover) | no |
| Moving parts | heartbeat thread | none |

**Recommendation: database lease.** It works through any pooler, operators can see it, and it
gives a fencing token. Its one cost (takeover waits for the TTL) is hidden by broker redelivery
time. Settings to start with: TTL 30 s, heartbeat every TTL/3, check `lost` before recording the
result (as the executor does). Phase 7: pass the fencing token into consequential use cases and
check it in the same transaction.

## 6. Doc changes needed

| Doc | Change |
|---|---|
| **06 §6.2, §5.1** | Await nodes check the database for an existing decision/answer before `interrupt()` (§4.1). |
| **06 §8** | Pin the versions in §3. Schema via `search_path`; pool settings; who runs `setup()` (§4.5). |
| **06 §13** | Executor algorithm from §1 (`started` / `resumed` / `recovered` / `ignored`); resume payload = event id only; `durability="sync"`; lock = database lease (§5). |
| **06 §14, §20** | Graph versioning rule (§4.4); close "execution lock/lease strategy" and "checkpointer implementation" in §20. |
| **08 §6.3** | Dispatcher: claim lease + `SKIP LOCKED`, `send_task(retry=False)`, `task_id = event_id`, backoff on failure. |
| **08 §10.2** | Database lease chosen; fencing token. |
| **08 §12** | `acks_late`, `reject_on_worker_lost`, prefetch 1, `visibility_timeout` > hard time limit, `unacked_restore_interval`/`throttle`; Windows workers do not restore (§4.3). |
| **08 §15, §16** | Workflow reconciler (maintenance) and stale `task_runs` sweep. |
| **03** | `event_receipts`, `workflow_leases`, `workflows.graph_version`; outbox `claimed_by`/`claimed_until`; unique `(complaint, kind, version)` on review requests, unique decision per review. |
| **12 Phase 7** | Carry `spikes/spike_a/tests/test_s*.py` as permanent tests; re-run s5 on Linux workers with the event loop and with the prefork pool. |
| **README** | Local Redis port warning (§4.6). |

## 7. Not covered (gaps)

- Linux workers (event loop and prefork pool, where `reject_on_worker_lost` applies). All runs were on Windows with `-P solo`.
- PgBouncer or a managed pooler in front of Postgres.
- Async graph (`ainvoke` + `AsyncPostgresSaver`).
- Cancellation (Doc 06 §15) beyond the executor's `ignored_cancelled` check.
- Real Redis restart is opt-in (`SPIKE_DOCKER=1`); it ran once and passed (§2.1), not in repeated runs.
- Load: no throughput test; wake time measured one workflow at a time.

## 8. How to run

```bash
docker compose up -d                 # from the repo root
cd spikes/spike_a
uv sync
uv run pytest                        # ≈ 6 min; creates database `spike_a`, Redis db 15
uv run pytest tests/test_s05_worker_killed.py -s   # one scenario, with prints
SPIKE_DOCKER=1 uv run pytest tests/test_s06_redis_down.py   # also restarts the Redis container
```

Logs of every worker and dispatcher: `results/logs/`. Measurements: `results/*.json`.
