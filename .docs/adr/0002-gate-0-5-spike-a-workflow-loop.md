# ADR 0002 — Gate 0.5: adjust, then go (workflow loop and retrieval components)

- **Status:** Accepted (2026-12-12, "adjust, then go")
- **Date:** 2026-12-12 (Spike A part: 2026-12-11)
- **Deciders:** Project owner
- **Related docs:** Doc 12 Phase 0.5 and Phase 7; Doc 06 §5.1, §6.2, §8, §13, §14, §20; Doc 08 §6.3, §10.2, §12, §15, §16; Doc 03; Doc 07 §3.1, §6–§10, §15, §16, §22.1; Doc 09 §15; `spikes/spike_a/REPORT.md`; `spikes/spike_b/REPORT.md`

## Context

### Spike A — workflow loop (Gate A: passed)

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

### Spike B — retrieval components (Gate B: not fully met)

Spike B indexed nine public manuals and asked 49 questions with known answers. Twelve of the 13 targets set in
advance were met, and all safety checks passed. The missed target is exact identifiers: 21 of 22 found in the top
five, where the target was all of them. The miss is an error code whose wiring-diagram page ranks above its diagnosis
page. A local reranker fixes that question but loses another, so there is no proven fix yet.

Three limits matter for this decision. The owner chose not to pay for embeddings, so retrieval was measured with a free
local model (`bge-small-en-v1.5`), **not** `gemini-embedding-2`. Two fixes and the similarity threshold were tuned on
the same questions they were measured on. No real LLM and no real customer manuals were used.

## Decision

**Adjust, then go**, for both parts. Phases 1–9 do not depend on the open retrieval points; those become entry
conditions for Phase 10.

### Workflow loop

Keep the architecture of Docs 06 and 08 (outbox → dispatcher → Celery →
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

Pinned (workflow): langgraph 1.3.2, langgraph-checkpoint 4.3.2, langgraph-checkpoint-postgres 3.3.0,
psycopg 3.3.10, psycopg-pool 3.3.4, celery 5.7.0, kombu 5.7.0, redis-py 8.2.0.

### Retrieval

Keep the design of Doc 07 (LangChain components, `PGVectorStore` on our own table, agent tool), with these rules:

8. **Hybrid search, with only identifiers sent to the keyword side.** Create a new `HybridSearchConfig` for every
   search: `langchain-postgres` 0.0.19 otherwise reuses the first search's text.
9. **Two guards against false answers:** a similarity threshold calibrated per embedding model, and a warning when an
   identifier from the question is in no manual the caller may see.
10. **Scope comes only from the server.** The tool has no organization or filter argument, and refuses extra ones.
    Citations must match evidence returned in the same run.
11. **Re-indexing uses `index()` with `SQLRecordManager`** (`scoped_full`, keyed by document version). Superseding or
    revoking a version must delete its chunks.
12. **Chunks of 1000 characters with 150 overlap** as the starting value, with table headers repeated in each piece.
13. **Reranker off** until Phase 10 measures it on real manuals.
14. **The embedding provider stays open**, behind LangChain's `Embeddings` interface. Development uses the local model.
    Customer text never goes to a provider's free tier.

**Entry conditions for Phase 10:** the PyMuPDF licence question is settled; the embedding provider is chosen by running
the same question set on each candidate; T1 is fixed or its target is changed by the owner; the evaluation is repeated
on real manuals with new questions and a real LLM.

Pinned (retrieval): langchain 1.6.0, langchain-core 1.9.4, langchain-classic 1.1.0, langchain-text-splitters 1.2.0,
langchain-postgres 0.0.19. The loader is not pinned until the licence is settled.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Keep the loop as designed (chosen, with rules) | Proven on all 13 scenarios; durable interrupts; no worker held while waiting | Needs the rules above; more moving parts than a state machine | — |
| Database state machine drives stages; LangGraph only inside nodes (Doc 12 stop option) | Fewer framework semantics to learn | Rebuilds routing, interrupts, and checkpoints by hand | No core assumption failed |
| Advisory lock instead of lease | Released immediately when the holder dies; no heartbeat | Holds a connection per running workflow; breaks behind transaction-mode poolers; no owner or fencing token | Faster takeover is hidden by redelivery time anyway |
| Rely on Celery redelivery only (no reconciler) | Less code | Default `visibility_timeout` is 1 h; restore scan ~100 s; Windows workers never restore | Doc 08 §10.2: correctness must not depend only on Celery delivery |
| Retrieval: vector search only | Simpler | Finds 14 of 22 exact identifiers, against 21 with hybrid | Error codes and part numbers are the main use case |
| Loader: Docling instead of PyMuPDF4LLM | MIT licence | About 14 times slower here; lost text inside flowcharts; wrong page numbers through its LangChain loader | Still the fallback if the PyMuPDF licence is refused |
| Deterministic chunk IDs instead of the record manager | No extra table | We would write and maintain the skip and cleanup code | `index()` already does both |
| Stop and simplify retrieval | Less to build | Gives up the part that found the identifiers | No core assumption failed |

## Consequences

- **Positive:** the riskiest part of the design is proven; failure handling is concrete and tested; Phase 7 starts from working, tested code patterns.
- **Negative / risks:** every await node must follow rule 2, enforced by review and tests; lease TTL adds takeover delay; graph changes need version discipline; not yet tested on Linux workers, the prefork pool, or behind a pooler. Retrieval quality is unproven for real manuals, for a real LLM, and for any embedding model other than the local one. PyMuPDF is AGPL-3.0 or paid, which may rule out the preferred loader.
- **Follow-up work:**
  - Docs 06, 08, 03 updated per `spikes/spike_a/REPORT.md` §6.
  - Phase 7: carry the spike scenarios as permanent tests; build the reconciler and stale-run sweep; re-run worker-kill on Linux (event loop and prefork); pass the lease fencing token into consequential use cases.
  - Docs 03, 07, 09, 12 updated per `spikes/spike_b/REPORT.md` §7.
  - Phase 10: carry the Spike B question set and safety tests; meet the entry conditions above.
  - README: local Redis port warning.
  - Doc 01 §1.16, row 12: add the hybrid-search rules and the open loader and embedding choices.

## Documents updated

Updated on 2026-12-12, at the start of Phase 1:

- Doc 01 §1.16 — rows 12 and 14: hybrid-search rules, gate result, open retrieval points.
- Doc 03 §4.7, §4.14, §7, §8, §14 — review uniqueness, knowledge chunk columns, `upsertion_record`, outbox claim columns, `event_receipts`, `workflow_runs.graph_version`, `workflow_leases`.
- Doc 06 §5.1, §6.2, §8, §13, §13.1, §14, §20 — await nodes check first, checkpointer settings, executor algorithm, lease, graph versions.
- Doc 07 §3.1, §6.2–6.4, §8.3, §8.4, §9.1–9.3, §10.3–10.6, §13, §15.1, §16, §22, §22.1 — Spike B results and rules.
- Doc 08 §6.2, §6.3, §10.2, §12, §15, §16, §23 — dispatcher, lease, Redis settings, reconciler.
- Doc 09 §15 — `doc_type` split from `content_type`; `identifiers_not_found`.
- Doc 12 Phases 7 and 10 — tests to carry over, entry conditions.
- `README.md` — local Redis address warning.
- `00_changelog.md` — revision 2.1.

Still open until Phase 10: the PDF loader (PyMuPDF licence), the embedding provider, and target T1 (21 of 22).
