# ADR 0003 — Synchronous database access and use cases

- **Status:** Accepted (2026-12-12)
- **Date:** 2026-12-12
- **Deciders:** Project owner
- **Related docs:** Doc 02 §2.7, §2.11, §2.16, §2.17; Doc 06 §8, §13; Doc 12 Phase 1

## Context

The same application use cases run in two places: the FastAPI process (screens and chat tools) and, from Phase 7,
Celery workers running LangGraph. Doc 02's examples use `async def`, but no document decides the question.

- Spike A proved the workflow loop with the synchronous `PostgresSaver` and synchronous use cases. The async graph and
  async saver were not tested.
- Celery's prefork workers run synchronous tasks.
- Async psycopg refuses to run on Windows' default event loop (`ProactorEventLoop`), which is what plain scripts and
  some ways of starting the server use on the development machine.

## Decision

SQLAlchemy sessions, repositories, and use cases are synchronous, on the psycopg 3 driver. FastAPI routes that use the
database are plain `def` functions, which FastAPI runs in its thread pool. Async routes (chat streaming, from Phase 5)
call use cases through the thread pool and never touch a session directly.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Sync everywhere (chosen) | One code path for API, workers, and graph nodes; matches what Spike A proved | Concurrent database requests are limited by the thread pool; async routes must not block by accident | — |
| Async everywhere | Natural in FastAPI and streaming | Workers need an event loop per task; needs the untested async saver; breaks on Windows' default loop | More risk, and no measured need |
| Both | Each side uses its native style | Two versions of sessions, repositories, and use cases | Duplicate business code |

## Consequences

- **Positive:** a use case behaves the same from a route, an agent tool, a task, or a graph node.
- **Negative / risks:** a blocking call inside an async route would stall the server. Phase 5 must add a test or a lint
  rule for this. Thread pool and connection pool sizes must be set together; load has not been measured.
- **Follow-up work:** Phase 5 defines the helper that async routes use.

## Documents updated

- Doc 02 §2.11 — decision stated; examples stay illustrative.
- `00_changelog.md` — revision 2.2.
