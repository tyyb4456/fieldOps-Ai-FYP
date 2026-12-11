# ADR 0002 — Gate 0.5 (Spike A): keep the outbox + Celery + LangGraph loop, with execution rules

- **Status:** Proposed (draft — Spike B not yet run; Gate 0.5 is decided when both spikes report)
- **Date:** 2026-12-11
- **Deciders:** Project owner
- **Related docs:** Doc 12 Phase 0.5 and Phase 7; Doc 06 §5.1, §6.2, §8, §13, §14, §20; Doc 08 §6.3, §10.2, §12, §15, §16; Doc 03; `spikes/spike_a/REPORT.md`

## Context

Doc 12 Phase 0.5 asks for proof, before Phase 1, that a workflow can sleep in a LangGraph
interrupt and wake through the transactional outbox, Celery, and the PostgreSQL checkpointer,
under the failure cases of Doc 06 §14/§17 and Doc 08 §20. If this failed, the fallback was to
drive stages from a database state machine and use LangGraph only inside nodes.

Spike A built the smallest real loop and ran scenarios 1–13 (plus one found during the spike)
as repeatable pytest tests with real worker and dispatcher processes, process kills, and TCP
outages of Redis and the checkpoint database. The full suite passed three times in a row.

The spike also found five things the docs do not yet say: a decision can be committed before
the graph reaches its interrupt; `invoke()` checkpoints asynchronously by default; broker
redelivery after a worker death depends on Redis-transport settings whose defaults are very
slow; renaming a waiting node silently ends its threads; and the checkpointer's `setup()` cannot
run inside an Alembic transaction.

## Decision

**Adjust, then go.** Keep the architecture of Docs 06 and 08 (outbox → dispatcher → Celery →
LangGraph with `PostgresSaver` in the `langgraph` schema), with these rules:

1. **Executor contract.** Per event: dedupe on an event receipt; take the workflow lock; read
   the checkpoint; then start, resume (only if the event's `wake_key` equals the pending
   interrupt's), continue a run that died mid-way (`invoke(None)`), or ignore. The resume payload
   is the event id only; nodes read decisions from the database.
2. **Await nodes check first.** An await node calls `interrupt()` only if no decision or answer
   is already stored.
3. **`durability="sync"`** on every workflow run.
4. **Execution lock: database lease** (`workflow_leases` row with TTL, heartbeat, and a fencing
   token), not a session advisory lock.
5. **Graph versioning.** Each workflow row stores `graph_version`; nodes a thread can wait in are
   never renamed or removed; new state fields are optional and read with `.get()`.
6. **Checkpointer tables** are created by a deploy step that calls `PostgresSaver.setup()` on an
   autocommit connection with `search_path=langgraph`; Alembic owns the schema and grants and
   ignores its tables.
7. **Redis transport settings** are part of the design: `acks_late`, `reject_on_worker_lost`,
   prefetch 1, `visibility_timeout` above the task hard time limit, and a short
   `unacked_restore_interval`. A workflow reconciler re-emits work for runs whose lease expired
   mid-run, so correctness does not depend on broker redelivery alone.

Pinned: langgraph 1.3.2, langgraph-checkpoint 4.3.2, langgraph-checkpoint-postgres 3.3.0,
psycopg 3.3.10, psycopg-pool 3.3.4, celery 5.7.0, kombu 5.7.0, redis-py 8.2.0.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Keep the loop as designed (chosen, with rules) | Proven on all 13 scenarios; durable interrupts; no worker held while waiting | Needs the rules above; more moving parts than a state machine | — |
| Database state machine drives stages; LangGraph only inside nodes (Doc 12 stop option) | Fewer framework semantics to learn | Rebuilds routing, interrupts, and checkpoints by hand | No core assumption failed |
| Advisory lock instead of lease | Released immediately when the holder dies; no heartbeat | Holds a connection per running workflow; breaks behind transaction-mode poolers; no owner or fencing token | Faster takeover is hidden by redelivery time anyway |
| Rely on Celery redelivery only (no reconciler) | Less code | Default `visibility_timeout` is 1 h; restore scan ~100 s; Windows workers never restore | Doc 08 §10.2: correctness must not depend only on Celery delivery |

## Consequences

- **Positive:** the riskiest part of the design is proven; failure handling is concrete and tested; Phase 7 starts from working, tested code patterns.
- **Negative / risks:** every await node must follow rule 2, enforced by review and tests; lease TTL adds takeover delay; graph changes need version discipline; not yet tested on Linux workers, the prefork pool, or behind a pooler.
- **Follow-up work:**
  - Docs 06, 08, 03 updated per `spikes/spike_a/REPORT.md` §6.
  - Phase 7: carry the spike scenarios as permanent tests; build the reconciler and stale-run sweep; re-run worker-kill on Linux (event loop and prefork); pass the lease fencing token into consequential use cases.
  - README: local Redis port warning.
  - Record the combined Gate 0.5 outcome after Spike B, in Doc 01 §1.16 if the decision register changes.

## Documents updated

- None yet (draft). On acceptance: Doc 06 §5.1, §6.2, §8, §13, §14, §20; Doc 08 §6.3, §10.2, §12, §15, §16; Doc 03; Doc 12 Phase 7; `00_changelog.md`.
