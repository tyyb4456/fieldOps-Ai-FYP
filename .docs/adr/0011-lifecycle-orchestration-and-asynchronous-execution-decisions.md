# ADR 0011 — Lifecycle orchestration and asynchronous execution decisions

- **Status:** Accepted (2026-12-18)
- **Date:** 2026-12-18
- **Deciders:** Project owner
- **Related docs:** Doc 03 §4.15, §8; Doc 06 §8, §13, §14; Doc 08 §7, §8, §11, §17; Doc 12 Phase 7;
  ADR 0002, ADR 0003, ADR 0006, ADR 0008, ADR 0010

## Context

Until Phase 7 a stand-in turns each lifecycle event into one use case, inside the dispatcher. Phase 7 replaces it
with a LangGraph graph that runs in Celery workers, saves its progress in PostgreSQL, and stops at each decision of a
person. Spike A (ADR 0002) proved the loop with a throwaway prototype.

The phase is built in four parts:

- **A.** The running foundation: checkpointer, leases with fencing, the executor, the `workflow` queue, retries, and
  failed tasks. Tested with a small test graph; the stand-in still runs the lifecycle.
- **B.** The lifecycle graph. New runs use it; runs of the stand-in finish on the stand-in.
- **C.** Investigation and the recommendation of a technician, with the assignment review screen.
- **D.** Recovery and proof: reconciler, sweep, commands for stalled runs, the Spike A scenarios as permanent tests,
  and Linux.

The owner accepted the plan and its 20 recommendations on 2026-12-18. Each decision names the part that builds it.

## Decision

### Accepted recommendations

1. **Two new packages:** `langgraph-checkpoint-postgres==3.3.0` and `psycopg-pool==3.3.4`. uv locks
   `langgraph-checkpoint` at 4.4.0 (the spike used 4.3.2); the spike's facts were tested again on 4.4.0 and hold. (A)
2. **Four parts**, A to D, each on its own branch. (all)
3. **Migrations 0021 (A) and 0022 (C).** Going down from 0021 removes the `langgraph` schema with its checkpoints;
   only CI does that. (A, C)
4. **Runs of the stand-in** (`graph_version='stand-in'`) finish on the stand-in; new runs use the graph. No data is
   deleted or changed. (B)
5. **No notification nodes** in Phase 7. The use cases post the cards; notifications are Phase 11. (B)
6. **Generated `completion_reports` move to Phase 11.** The admin keeps reviewing the technician's report. This
   changes the "Phase 7" note in ADR 0006, decision 3. (B)
7. **`INVESTIGATION_MODEL=off` by default.** Then the node saves a plain report. A failing model or a used-up budget
   saves the report as `unavailable`, and the lifecycle goes on. (C)
8. **Limits of the investigation:** 5 searches, 6 model calls, 90 seconds; a citation must be an evidence ID of the
   same run; its tokens count against the daily limit of the server. (C)
9. **Ranking without a model** in Phase 7: skill match, preferred skills, and open jobs, with reasons from these
   facts. (C)
10. **No `proposed` assignments.** The recommendation holds the ranked list, and `ApproveAssignment` stays. This changes
    the "Phase 7" note in ADR 0006, decision 24. (C)
11. **"Needs revision" is the existing reject**, with a comment. At most 3 rejections per work order, counted since it
    was created or since the last release. (C)
12. **Manual selection** after the cap: a review marked `manual_selection`, on the same endpoint. A technician who is
    not eligible still gets `409`. (C)
13. **Retries:** transient errors are tried again 5 times, 5 to 60 seconds apart, with jitter. Permanent errors are
    saved in `task_failures` and not tried again. (A)
14. **Schedule and limits:** the reconciler every minute and the sweep every 10 minutes, on `general`. A run stops
    after 50 steps; tasks have limits of 9 and 10 minutes. Workers with `-Q workflow` serve the new queue. (A, D)
15. **Stalled runs and recovery are commands only:** `workflows status`, `stalled`, `recover <run>`,
    `retry-event <event>`, each audited with a reason. (D)
16. **Checkpoints of finished runs are deleted after 30 days** by an hourly job. The business records stay. (D)
17. **Tool calls of the investigation are not saved in `tool_executions`.** Only counts and evidence IDs. Tracing stays
    off. (C)
18. **A Linux test** in CI (Ubuntu, `solo` and `prefork`) and once here in a throwaway container made from
    `pgvector/pgvector:pg17`. (D)
19. **The assignment review screen** shows the ranked list with reasons, a short investigation summary, "attempt 2 of
    3", and a notice when the selection is manual. (C)
20. **No real model calls** in Phase 7. (all)

### Decisions made while building Part A

21. **The checkpoint tables are a deploy step.** Migration 0021 creates the schema `langgraph` and takes all rights on
    it from `PUBLIC`. The command `python -m app.commands setup-checkpointer` then calls `PostgresSaver.setup()` on an
    autocommit connection, after `alembic upgrade head`. A second run changes nothing. CI runs it, also twice after a
    full downgrade and upgrade. The application never runs it.
22. **One pool of checkpoint connections per worker process**, made the first time a task needs it (the prefork pool
    starts processes after the import), with at most `CHECKPOINT_POOL_SIZE` (4) connections and the settings of Spike
    A. Its connections are named `fieldops-checkpoints` in `pg_stat_activity`.
23. **The executor knows no graph.** A definition gives the version, the graph, the first input, the stage, and the
    final status. The run's `graph_version` chooses it; an unknown version is permanent. Part A has only the test
    graph; `DEFINITIONS` is empty until Part B.
24. **The lease is a row in `workflow_leases`.** Taking it is one `INSERT … ON CONFLICT DO UPDATE` that succeeds only
    when the lease is free or ran out, and raises the token by one. Time comes from the database, never from the
    worker. A thread renews it every third of its time. A worker that finds the lease taken raises `WORKFLOW_BUSY`
    and is tried again; a worker that lost it writes nothing more and raises `WORKFLOW_LEASE_LOST`.
25. **The fence is checked in the use case's transaction.** `CreateWorkOrder`, `PrepareAssignmentReview`,
    `RequestCompletionDetails`, `FinalizeWorkOrder`, and `EndWorkflowRun` accept a fence. They lock the complaint
    first, then read the lease row `FOR SHARE`. A takeover therefore waits until that write is committed, and a
    worker with an old token gets `WORKFLOW_LEASE_LOST` with nothing written. Without a fence (the stand-in) they
    work as before.
26. **What the interrupt holds:** only `wake_key` and `waiting` (`human` or `external`). `workflow_runs.waiting_for`
    holds the key, and the status is `waiting_for_human` or `waiting_for_external`. A wake event with another key is
    `ignored_stale`.
27. **Outcomes in the receipt** (consumer `workflow`): `started`, `resumed`, `recovered`, `ignored_stale`,
    `ignored_not_started`, `ignored_cancelled`, `ignored_finished`. A duplicate gets no second receipt.
28. **A permanent error marks the run `failed`**, with the class of the error as `last_error_code`, never its
    message. A transient error leaves the run as it is, and the next try continues from the checkpoint.
29. **The envelope of a workflow event** (version 1) has the event's IDs, its type, its organization, its correlation
    ID, and only the short values of its payload. The worker checks that the organization of the run is the
    organization of the envelope. The event ID is the task ID.
30. **Each event type has one consumer.** The dispatcher refuses to start when a type is both a workflow event and a
    job.
31. **`task_failures` holds IDs only.** Its reference may hold only `event_id`, `event_type`, `record_id`, `run_id`,
    `workflow_id`, `complaint_id`, and `task_id`. One open row per task and reference counts `attempts`. Every Celery
    task that fails for good, and every outbox event that the dispatcher gives up on, adds a row. Saving it never
    makes a task fail. It is not a tenant table, because a failure may have no organization.
32. **The dispatcher's wait has jitter:** a random value between half and all of the wait.
33. **Graphs live in `app/workflows`**, which may import LangGraph, the domain, and the application, but no database,
    no Celery, and no configuration (tested in `test_architecture.py`). Only the checkpointer factory imports the
    Postgres saver.

### Decisions made while building Part B

34. **The graph is `lifecycle-1`** (`app/workflows/lifecycle.py`). Its nodes read the business records again before
    they route or wait (`ReadLifecycleFacts`), and keep only IDs, the round of assignment reviews, the stage, and the
    outcome in the state. Each node returns where it goes next.
35. **Every lifecycle event goes to the `workflow` queue.** The worker's router finds the complaint's run (the event's
    run number, or the current pass). A run of the stand-in gets the stand-in's step in the worker; any other run gets
    the executor. `ComplaintCreated` and `ComplaintReopened` start a run with `graph_version` `lifecycle-1`, as
    `pending` until the executor begins. A pass that is over before it began gets no run.
36. **A third kind of key, `work:<work order>`,** is the key of every wait after the assignment. A release must wake
    the run wherever it waits, and one key per work order does that without a query.
37. **A fourth kind of event, `cancel`.** `ComplaintCancelled` resumes whatever the run waits for. The node sees the
    cancelled complaint and ends the run as `cancelled`. A use case that refuses because of the cancellation does the
    same; another refusal that no route covers fails the run (`UNEXPECTED_LIFECYCLE_STATE` or the use case's code).
38. **A graph run ends itself** through the executor (`completed` or `cancelled`). `ComplaintRejected` and
    `WorkOrderCompleted` end only runs of the stand-in.
39. **The keys of the steps** come from the run and the step: `wf-<run>-work-order`, `wf-<run>-assignment-<round>`,
    `wf-<run>-details-<report>`, `wf-<run>-finalize-<work order>`.
40. **Admin decisions are `waiting_for_human`**, including the report review; the customer's answer and the
    technician's work are `waiting_for_external_input`.
41. **Events:** the new `InformationRequestCancelled` (`CancelInformationRequest` wrote none, so a run that waited for
    the customer's answer would have waited forever), `work_order_id` in `InformationRequestAnswered`, and `kind` in
    the `InformationRequested` of the admin's two decisions.
42. **No Redis for the local app, `demo-lifecycle`, the evaluation, and the tests:** they run the same router and graph
    in their own process (`direct_workflow_handlers`). `dispatch-outbox` no longer runs the stand-in itself; it only
    publishes. `devtools.try_it` and the evaluation run `setup-checkpointer` on their databases.
43. **`workflow_actor` moved** to `app/application/workflow_runs/actor.py`, because the graph may not import the
    commands.

### Decisions made while building Part C

The owner accepted the plan of Part C and its 10 recommendations on 2026-12-19 (44 to 53).

44. **The graph stays `lifecycle-1`.** Only `investigate_complaint`, `recommend_technician`, and
    `prepare_assignment_review` changed; no node a run can wait in did. The new state fields
    (`investigation_report_id`, `recommendation_id`) are optional, so runs that waited before go on.
45. **One investigation per work order.** `investigate_complaint` looks for the work order's report
    first. A rejection or a release goes back only to `recommend_technician`; a reopen has a new work
    order and so a new investigation. The investigator runs outside of any transaction; the report is
    saved by `RecordInvestigation` with the fence and the key `wf-<run>-investigation-<work order>`.
46. **Three statuses of a report:** `plain` (no model: facts from the database, never the customer's
    words), `completed` (findings with checked citations), and `unavailable` with a reason:
    `model_error` (also no key), `budget`, `time_limit`, `call_limit`, or `invalid_output`. A
    citation of an evidence ID that the run never returned makes the whole answer `invalid_output`;
    nothing is cleaned up. The report saves counts, tokens, the model's name, and the source
    references of the cited evidence, never the agent's messages.
47. **The limits are middleware.** `ToolCallLimitMiddleware` (5 searches), `ModelCallLimitMiddleware`
    (6 calls, then the loop ends), and a watch that checks 90 seconds before each model call and each
    search, counts tokens, and tries the reserve model when the main one cannot be reached. A model
    call that has started is not cut off; the provider's own time limit applies to it.
48. **The budget is the server's.** Before the agent starts, today's tokens of agents and
    investigations are compared with `LLM_TOKENS_PER_DAY`. An investigation has no person, so the
    limit for each person does not apply; the chat's count for everybody includes investigation tokens.
49. **`search_technical_knowledge` is a port with a stub.** `KnowledgeRetrieval.search(scope, request)`
    always returns "no relevant approved knowledge found" until Phase 10. The agent chooses the query,
    `doc_type`, `content_type`, and `limit` (at most 5); any other argument is refused. Evidence IDs
    (`ev-1`, `ev-2`, …) are valid in one investigation.
50. **Ranking `rules-1`:** skill levels of the required skills, then preferred skills, then fewer open
    jobs, then who is free sooner; name and ID break ties. The reasons are codes (`expert_skills`,
    `preferred_skills`, `open_jobs`, `free_now`). The screen ranks the live list with the same rules,
    so "Check again" stays right; `technician_recommendations` is the record of what the workflow
    proposed, with a snapshot of the facts, the counts of failed rules when nobody is eligible, and
    the comments of earlier rejections (staff only).
51. **The cap is counted, not stored as a counter.** `PrepareAssignmentReview` counts the rejected
    assignment reviews of the work order since its last approved one. A release always follows an
    approval, so this is "since it was created or last released". It saves `attempt` and, from the 4th
    review on, `manual_selection`. Migration 0022 gives old assignment reviews their attempt the same
    way; none of them becomes manual.
52. **A manual review offers only `approve`.** `RejectAssignment` refuses it with
    `409 MANUAL_SELECTION_REQUIRED`. When nobody is eligible, the review waits until the setup data
    changes, as before. There is no `escalate_manual_assignment` node.
53. **No new event and no endpoint.** The review details carry the rank and its reasons, the
    investigation, `attempt`, and `manual_selection`. `GET /complaints/{id}/technician-recommendations`
    (Doc 09 §13.1) waits for the admin agent's tools in Phase 8.

### Decisions made while building Part D

The owner accepted the plan of Part D and its 5 recommendations on 2026-12-20. The decisions
below were made while building it; `dismiss-failure` answers an open question of the plan.

54. **A run is stalled** when it is `pending` or `running`, has a graph version that is not the
    stand-in's, has no live lease, and has not changed for `WORKFLOW_STALL_SECONDS` (300). A run
    that waits for a person or an answer is never stalled.
55. **The reconciler does not read checkpoints.** Every minute it writes a `WorkflowRecover`
    event for each stalled run (`complaint_id`, `run_id`, `run_number`) and adds one to
    `recover_count`, in one transaction, with `SKIP LOCKED`. The router turns the event into the
    kind `recover`, and the executor decides from the checkpoint. So the general workers need no
    checkpoint connections for it.
56. **The executor's `recover`:** an empty checkpoint starts the run (its start event was lost,
    or its worker died before the first checkpoint); a next step continues it; a waiting run is
    resumed, and its node looks in the database again and waits again when nothing is there;
    an ended graph only saves its final status. The outcome is always `recovered`.
57. **`recover_count` counts tries since the last progress.** Saving progress resets it to 0.
    At `WORKFLOW_RECOVER_LIMIT` (3) the reconciler stops, and the sweep (every 10 minutes) marks
    the run `failed` with `STALLED` once its last try is longer ago than the hard time limit
    (600 s), and adds a `task_failures` row (task `general.sweep_stalled_workflows`, run and
    complaint IDs). The run itself is the "task record" of Doc 08 §15; there is no table of tasks.
58. **A failed run gets `finished_at`.** Migration 0023 gives it to old failed runs too.
59. **Checkpoints are deleted with `delete_thread`** for runs `completed` or `cancelled` 30 days
    ago (`CHECKPOINT_RETENTION_DAYS`), 100 runs at a time, and only then is
    `checkpoints_deleted_at` set, so a crash in between only deletes again. Failed runs keep
    theirs, because `workflows recover` needs them (this narrows recommendation 16).
60. **The commands** (`python -m app.commands workflows ...`): `status`, `stalled`,
    `recover <run> --reason`, `retry-event <event> --reason`, and `dismiss-failure <failure>
    --reason`. A change and its audit event (system actor, source `command`, the reason, at most
    500 characters) are one transaction. `recover` puts a failed run back to `running`, clears
    its error and tries, writes a `WorkflowRecover` event, and resolves the open failures of the
    run and of its complaint's events; it refuses ended runs, runs of the stand-in, runs whose
    checkpoints were deleted, and runs whose lease is held. `retry-event` puts the event back to
    `pending` with no attempts, and refuses one that has a receipt or is still pending. A failure
    of no organization has no audit event (`audit_events` belongs to organizations); its
    dismissal is in the log.
61. **The proof is a test package of its own,** `tests/integration/proof/`, with the marker
    `proof`, outside the normal integration run. Each test has its own organization and Redis key
    prefix, and starts real dispatcher and worker processes of a test-only Celery app, which is
    `build_celery()` with the real graph plus faults armed by the environment: exit after the
    work order's commit, pause there, exit after publishing, and checkpoint connections through
    a proxy that the test cuts. A fault fires once across all processes of a test.
62. **CI** has a job "Workflow proof" on Ubuntu that runs the scenarios with the `solo` and the
    `prefork` pool. On Windows the prefork tests and the broker-redelivery test are skipped
    (no prefork pool; idle workers never restore messages); the reconciler test runs everywhere.
63. **Settings:** `WORKFLOW_STALL_SECONDS` (300), `WORKFLOW_RECOVER_LIMIT` (3),
    `CHECKPOINT_RETENTION_DAYS` (30). The task limits (540 and 600 s) moved to `app/workers/jobs.py`.
64. **A stale event brings a row that is behind up to date.** Found by scenario 12: when the
    checkpoint database goes away in the middle of a run, LangGraph may raise the error only at
    the end of `invoke`, after the graph has reached its next wait. The executor treats it as
    transient and saves nothing; the retried event is then stale. When it ignores a stale event
    for a run whose row is still `pending` or `running`, the executor now saves the
    checkpoint's progress with the receipt, so the run does not look stuck until the reconciler
    comes.
65. **A graph has ended only when it has neither a next node nor a task.** Found by scenario 12
    on Linux: when the checkpointer saves a step's writes and goes away before the checkpoint
    after them, LangGraph shows those writes in the values, no `next`, and the step among the
    `tasks`. The graph looked ended, and the retry (or a recover event) marked the run
    `completed` in the middle. The executor now counts the tasks too: such a run goes on from the
    saved writes and is `recovered`. A permanent test fails the checkpoint at three such points.

## Consequences

- A run that waits holds no worker, no transaction, and no lease.
- Two workers never advance the same run, and a worker that was too slow cannot write after a takeover.
- A failed task is visible in the database, without the text of a person.
- Deploys have one more step after the migrations: `setup-checkpointer`.
- Since Part B, complaints move on only when a worker listens to the `workflow` queue (or, locally, the dispatcher
  runs the workflow itself).
- The notifications of Phase 11 need the lifecycle events too. Decision 30 then needs a change, or the notifications
  hang off the workflow's handling.

## Real model calls

None in Phase 7 so far.

| Date | Part | Model | Calls | Tokens | Why |
|---|---|---|---|---|---|
| — | — | — | 0 | 0 | — |

## Not done in Part C

- Real retrieval (Phase 10): the stub finds nothing, so a completed report has no source yet.
- `GET /complaints/{id}/technician-recommendations` (Phase 8, with the admin agent's tools).
- The investigation with a real model was not tried: `INVESTIGATION_MODEL=agent` is tested only with
  fake models (decision 20).

## Not done in Part A

Everything listed here was built in Part D: `recover_count`, the reconciler, the sweep, the
commands for stalled runs and for `task_failures`, the deletion of old checkpoints, and the Spike A
scenarios with real worker processes on Linux.

## Not done in Part D

- A connection pooler in front of PostgreSQL was not tested (Doc 06 §13.1).
- A wake event that is lost while its run waits (for example after Redis lost its data) is not
  found automatically: the run waits, and `workflows recover <run>` wakes it.
