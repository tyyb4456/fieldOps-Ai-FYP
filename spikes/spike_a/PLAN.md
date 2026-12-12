# Spike A — plan (sleep-and-wake loop)

Throwaway. Nothing here is imported by `backend/`. Doc 12 Phase 0.5, Docs 06 and 08.

## Shape

```
use case (one tx: business row + outbox row)
      │
outbox table ──► dispatcher (claim w/ lease + SKIP LOCKED, publish, mark dispatched)
                      │  Redis (Celery broker)
                      ▼
               Celery worker (solo pool, acks_late, reject_on_worker_lost)
                      │  executor: dedupe → lock → match pending interrupt → invoke → record
                      ▼
               LangGraph + PostgresSaver (schema `langgraph`, durability="sync")
```

Database `spike_a` in the Phase 0 Postgres. Schemas: `app` (domain, outbox, leases, logs), `langgraph` (checkpointer).

## Graph

```
load_context → verify_review → await_decision (interrupt) → load_decision ─┬ approve → create_work_order → prepare_assignment_review
                    ▲                                                     │        → await_assignment (interrupt) → load_assignment_decision
                    │                                                     │              ├ approved → finish
                    │                                                     │              ├ rejected, attempts < 3 → prepare_assignment_review (v+1)
                    │                                                     │              └ rejected, attempts = 3 → manual review → await_assignment
                    │                                                     ├ reject → notify_outcome → finish
                    └──── (new version) ◄── await_information (interrupt) ┘ request_changes
```

Every interrupt carries a `wake_key` (`review:<id>` / `info:<id>`). The executor resumes only
if the event's `wake_key` equals the pending interrupt's. The resume payload is never read for
the decision: `load_*` nodes read the database.

## Components

| File | What |
|---|---|
| `spike/schema.sql` | complaints, review_requests (unique complaint+kind+version), decisions (unique review), information_requests, work_orders (unique complaint), outbox, event_receipts, workflows, workflow_leases, node_runs, effects, faults |
| `spike/usecases.py` | create_complaint, decide_review, answer_information_request, get-or-create helpers (all idempotent, one tx each) |
| `spike/graph.py` | the graph above |
| `spike/locks.py` | `LeaseLock` (row with TTL + heartbeat + token) and `AdvisoryLock` (session lock on a dedicated connection) |
| `spike/executor.py` | handle one event |
| `spike/celery_app.py` | Celery app + `workflow.handle_event` task |
| `spike/dispatcher.py` | outbox dispatcher loop |
| `spike/faults.py` | DB-driven fault points (`os._exit`, sleep), consumed once |
| `spike/proxy.py` | TCP proxy the tests can cut (Redis outage, checkpointer outage) |

## Scenario → test

| # | Test file | Injection |
|---|---|---|
| 1 | `test_s01_waiting_is_free.py` | kill all workers + dispatcher while waiting; check queue, unacked, running tasks |
| 2 | `test_s02_atomic_commit.py` | exception inside decision tx |
| 3 | `test_s03_duplicate_event.py` | publish same event twice; reset outbox row to pending |
| 4 | `test_s04_race.py` | two workers same event; threads + barrier on executor, both lock types |
| 5 | `test_s05_worker_killed.py` | `os._exit` after work order committed, before checkpoint |
| 6 | `test_s06_redis_down.py` | cut broker proxy during commit |
| 7 | `test_s07_dispatcher_crash.py` | `os._exit` after publish, before mark |
| 8 | `test_s08_interrupt_rerun.py` | count node runs; forged resume payload |
| 9 | `test_s09_stale_decision.py` | decision on old version; stale wake event |
| 10 | `test_s10_info_loop.py` | request changes → answer → v2 → approve |
| 11 | `test_s11_rejection_cap.py` | 3 rejections with full process restart in between |
| 12 | `test_s12_checkpointer_down.py` | cut checkpointer proxy mid-node |
| 13 | `test_s13_wake_time.py` | measure commit → node start, write `results/wake_time.json` |
| facts | `test_facts_state_schema.py`, `test_facts_checkpointer.py` | state gains a field; schema/setup facts |

Gate A = all of 1–12 green in repeated runs (`pytest --count N`).

## Lock decision method

Implement both, run 4 and 5 against both, compare: correctness, takeover time after kill,
pooler compatibility (PgBouncer), observability, zombie risk.
