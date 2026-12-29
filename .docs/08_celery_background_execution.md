# 08 --- Celery Background Execution

## 1. Purpose

This document defines FieldOps AI's background execution architecture
using Celery. It covers task boundaries, queue design, dispatch
reliability, retries, idempotency, worker configuration, scheduling,
failure handling, observability, and integration with LangGraph and
document ingestion.

The goal is to execute asynchronous work reliably without blocking HTTP
requests, holding workers while humans decide, or duplicating business
operations after retries.

## 2. Responsibilities and separation

  ---------------------------------------------------------------------
  Component                          Responsibility
  ---------------------------------- ----------------------------------
  FastAPI                            Authenticate requests, validate,
                                     execute short application
                                     operations, return responses

  Application/domain                 Business validation,
                                     authorization, transactions, state
                                     changes

  PostgreSQL                         Source of truth for business
                                     records, outbox, task/job records,
                                     audit

  Transactional Outbox               Reliably record work to dispatch
                                     alongside a business transaction

  Celery                             Execute asynchronous jobs and
                                     bounded workflow runs

  Redis broker                       Deliver task messages to workers

  LangGraph                          Workflow progression, graph state,
                                     checkpoints, interrupts/resume

  Checkpointer                       Persist graph checkpoint state

  Celery Beat                        Schedule periodic jobs

  Object storage                     Original files, evidence, report
                                     assets, ingestion artifacts
  ---------------------------------------------------------------------

Celery is the execution infrastructure. It does not define the business
lifecycle. LangGraph does not replace Celery's worker pool. Redis does
not replace PostgreSQL.

### 2.1 Chat execution versus lifecycle execution

Celery may be used for bounded asynchronous work required by chat (for
example, expensive retrieval, report/artifact work, or execution that
exceeds request limits) according to the API/streaming contract. Normal
conversational turns should not automatically be dispatched as complaint
lifecycle tasks.

The complaint lifecycle graph is dispatched/resumed by persisted
business events and outbox messages. Admin conversational deliberation
and technician chat turns do not keep the lifecycle worker alive. Only
validated, persisted business events (such as an approval decision or
technician update) trigger lifecycle resumption when appropriate.

Conversational agent execution and lifecycle graph execution have
separate state identities, resource limits, and observability, even if
both use LangGraph infrastructure internally.

## 3. High-level architecture

``` mermaid
flowchart TD
    API[FastAPI / Application] --> DB[(PostgreSQL)]
    DB --> OUT[Transactional Outbox]
    OUT --> DISP[Outbox Dispatcher]
    DISP --> REDIS[(Redis Broker)]
    REDIS --> W1[Workflow Workers]
    REDIS --> W2[Ingestion Workers]
    REDIS --> W3[Notification Workers]
    REDIS --> W4[General Async Workers]

    W1 --> LG[LangGraph Executor]
    LG --> CP[Persistent Checkpointer]
    LG --> DB

    W2 --> ING[Knowledge Ingestion Pipeline]
    ING --> OBJ[Object Storage]
    ING --> DB

    W3 --> NOTIF[Notification Providers]
    NOTIF --> DB

    BEAT[Celery Beat] --> REDIS
    BEAT --> SCHED[Scheduled Task Dispatch]
```

Workers execute bounded tasks. A task can finish successfully, fail,
retry, or persist a waiting state and exit. Long human waits are not
represented by worker sleep.

## 4. Workload categories

Initial task categories:

### 4.1 Workflow execution

-   Start complaint workflow after complaint creation.
-   Resume workflow after a persisted approval decision.
-   Resume workflow after technician input or completion submission.
-   Execute bounded graph work until completion, interrupt, or
    controlled yield.

### 4.2 Knowledge ingestion

-   File validation.
-   Text/layout extraction.
-   OCR.
-   Normalization and metadata enrichment.
-   Chunking.
-   Embedding generation.
-   Quality checks.
-   Publishing a document version.

### 4.3 Notifications

-   Notify customer/admin/technician after persisted business events.
-   Send in-app, email, and push notifications (WhatsApp and SMS are deferred; Doc 12 §3.4).
-   Track delivery attempts and provider results.
-   Retry transient provider failures.

### 4.4 Reports and exports

-   Generate report files from persisted facts.
-   Produce large exports.
-   Create thumbnails or derived assets when required.
-   Store artifacts in object storage and persist references.

Report generation can be a task if computationally expensive, but
business workflow routing and review policy remain in
LangGraph/application logic.

### 4.5 Scheduled maintenance

-   Outbox polling/dispatch.
-   Stale workflow detection.
-   Retry/recovery dispatch.
-   Notification retry scheduling.
-   Document expiration/supersession checks.
-   Cleanup of temporary artifacts under retention policy.
-   Operational health checks.
-   Setup data: expire invitations, expire stale imports,
    purge import files and raw rows under the retention rule.
-   Closing the loop: close complaints whose customer
    confirmation is overdue (§14.3).

Do not use periodic tasks to poll every workflow continuously when
event-driven execution can resume it directly.

### 4.6 Setup imports and invitations

-   Validate an uploaded CSV without changing business data.
-   Commit a validated import through the application use cases.
-   Send, resend, and revoke invitation emails through Clerk.

Details: §13.1 and §14.2.

## 5. Task design principles

1.  **Tasks are bounded.** A worker should perform a finite unit of work
    and exit.
2.  **Tasks are idempotent.** Duplicate delivery must not duplicate
    consequential business operations.
3.  **Task payloads are small.** Pass IDs and metadata, not large files,
    full conversation histories, secrets, or entire graph state.
4.  **Business operations use application services.** Celery task code
    should not duplicate business rules.
5.  **Persist before dispatch.** Work must be durably recorded before it
    is queued.
6.  **Retries are classified.** Retry transient failures; do not retry
    permanent validation or authorization failures blindly.
7.  **Unknown outcomes are reconciled.** A timeout does not prove a
    mutation failed.
8.  **No human wait inside a task.** Persist waiting state, checkpoint,
    and exit.
9.  **Concurrency is explicit.** Prevent simultaneous executions of the
    same workflow or operation where they can conflict.
10. **Task messages are not trusted business input.** Validate task
    payload and reload authoritative state.

## 6. Transactional Outbox

The Outbox pattern prevents losing a task dispatch when a business
transaction commits but the broker enqueue fails, or when enqueue
succeeds but the application crashes before recording dispatch.

### 6.1 Example: complaint creation

``` mermaid
sequenceDiagram
    participant T as Tool / Application Use Case
    participant DB as PostgreSQL
    participant O as Outbox Dispatcher
    participant R as Redis Broker
    participant C as Celery Worker

    T->>DB: Transaction: create complaint + outbox event
    DB-->>T: Commit
    O->>DB: Claim pending outbox event
    O->>R: Publish task
    R-->>O: Broker confirms (as configured)
    O->>DB: Mark dispatched
    R->>C: Deliver task
    C->>DB: Load complaint and workflow state
    C->>C: Execute bounded graph run
```

### 6.2 Outbox event fields

Illustrative fields: - `event_id` - `event_type` - `aggregate_type` -
`aggregate_id` - `organization_id` - `payload` (small, versioned) - `created_at` -
`available_at` - `attempt_count` - `dispatched_at` - `last_error` -
`status` - `correlation_id` - `claimed_by` - `claimed_until`

The actual schema is in Doc 03 §7.

### 6.3 Dispatcher behavior

The dispatcher should: - Claim a bounded batch of eligible rows. - Use a
safe concurrent claiming mechanism (e.g. leases/row locking). - Publish
tasks with stable event IDs. - Mark dispatch only after the configured
broker-confirmation strategy. - Release or expire claims after
crashes. - Retry dispatch failures with bounded backoff. - Avoid
blocking a transaction on broker availability.

Built in Phase 3 (ADR 0006) as the command `dispatch-outbox`. It runs the
stand-in workflow itself, and publishes the events of invitations to Celery
(§14.2): - Four events have no receiver today (`WITHOUT_RECEIVER` in
`app/workers/publisher.py`), and are marked as sent. A test fails for an
event that is neither there nor handled (ADR 0016). - An event without a handler is
never claimed and stays `pending`, so it is not lost before its handler
exists. - Only the database clock decides what is due and when a claim
ends. - After eight attempts an event is `failed`. - A broker that does not
answer is not a failed attempt: the event waits 15 seconds, as often as
necessary, and the other events go on. - `last_error` holds the kind of
error, never its text. - A database that is away does not end it
(Phase 12, Part E). - The log has one line for each event that was sent on, with the ID
of the request that saved it.

Until Phase 7, Part B its handlers were the stand-in workflow
(`app/commands/workflow.py`). Since Part B every lifecycle event goes to the
`workflow` queue (ADR 0011). The worker's router finds the complaint's run: a run
whose `graph_version` is `stand-in` gets the stand-in's step below, in the worker;
every other run gets the lifecycle graph (Doc 06 §5.5). The local app, the
command `demo-lifecycle`, the evaluation, and the tests run the same router and
graph in their own process, without Redis (`direct_workflow_handlers`). The
stand-in's steps, for its own runs only:

| Event | Step |
|---|---|
| `ComplaintCreated`, `ComplaintReopened` | `StartWorkflowRun` |
| `ComplaintApproved` | `CreateWorkOrder` |
| `WorkOrderCreated`, `AssignmentRejected`, `AssignmentReleased` | `PrepareAssignmentReview` |
| `CompletionSubmitted` (incomplete) | `RequestCompletionDetails` |
| `ReportAccepted` | `FinalizeWorkOrder` |
| `WorkOrderCompleted`, `ComplaintRejected`, `ComplaintCancelled` | `EndWorkflowRun` |

The event ID is the idempotency key. An event that no longer fits the
complaint's status is done without an effect; trying it again would not help.

Confirmed in Spike A (ADR 0002):

-   Claim with `SELECT ... FOR UPDATE SKIP LOCKED`, set `claimed_by` and
    `claimed_until`, and commit before publishing. An expired claim can be
    taken by another dispatcher.
-   Publish with `send_task(..., retry=False)` and a short broker
    connection timeout (2 seconds). The outbox row is the retry.
-   Use the event ID as the Celery `task_id`.
-   On failure, save `last_error`, raise `attempt_count`, and move
    `available_at` forward with backoff.

A message may be published more than once. Consumers must deduplicate or
be idempotent.

Outbox dispatch is generally at-least-once, not exactly-once. The design
relies on idempotency and reconciliation.

## 7. Task envelope

Use a versioned, small task payload.

Illustrative envelope:

``` json
{
  "event_id": "event-id",
  "task_type": "workflow.resume",
  "schema_version": 1,
  "workflow_id": "workflow-id",
  "complaint_id": "complaint-id",
  "organization_id": "organization-id",
  "trigger": "admin_decision_persisted",
  "correlation_id": "correlation-id"
}
```

Built in Phase 7, Part A (ADR 0011): the task `workflow.run_event` gets a
`WorkflowEnvelope` with `version` 1, `event_id`, `organization_id`,
`event_type`, `aggregate_id`, `correlation_id`, and `ids`: only the values of the
event that are short text, numbers, or empty, never a list or an object. A
router of the workflow turns it into a start, a wake, or a recovery.

**Another version of a message (Phase 12, Part I, ADR 0016).** A worker refuses a version that it does not know, and it throws a
task away whose name it does not know. So a release exchanges the workers before the dispatcher and beat, and on the way back
the other way round, after the queues were empty once. When the number of the version is another one, old and new programs
cannot work side by side: then the script stops the app, lets the old workers end what is there, and there is no way back.

Payloads should contain references, not authority: - IDs. -
Trigger/event references. - Schema version. - Correlation information.

Workers load current business records and validate that the event is still applicable. The envelope's `organization_id` is checked against the loaded record; a mismatch is a permanent failure, never a retry (Doc 11 §5.1).

Do not pass: - Access tokens. - Passwords. - Large documents. -
Unbounded message history. - Untrusted identity/role assertions. - Full
database records as stale snapshots.

## 8. Queue topology

Start with a small, workload-separated set of queues to prevent one
expensive workload starving another.

Illustrative queues:

  -----------------------------------------------------------------------
  Queue                   Workload                Worker profile
  ----------------------- ----------------------- -----------------------
  `workflow`              LangGraph               Moderate concurrency,
                          execution/resumption    bounded tasks

  `ingestion`             Extraction, OCR,        Resource-aware,
                          embeddings              potentially lower
                                                  concurrency

  `notifications`         External delivery       High concurrency, I/O
                                                  oriented

  `general`               Miscellaneous async     Default profile
                          tasks                   

  `maintenance`           Periodic housekeeping   Low concurrency
                          and recovery            
  -----------------------------------------------------------------------

Built in Phase 4.5 (ADR 0008): `general` and `notifications`. `general` also
does what the table calls maintenance, so that queue does not exist.
`validate_import` and `commit_import` run on `general`; `send_invitation` and
`revoke_clerk_invitation` run on `notifications`. A worker without `-Q` listens
only to these two.

Phase 7, Part A adds `workflow` (ADR 0011). It has only `workflow.run_event`.
Run its workers on their own: `celery -A app.workers.celery_app worker -Q
workflow`. Each event type has exactly one consumer: the dispatcher refuses to
start when a type is both a workflow event and a job.

Phase 10 adds `ingestion` (ADR 0014). It has `check_document` (Part B) and `prepare_document` (Part C). Run
its worker on its own too, with one task at a time: `-Q ingestion
--concurrency 1`. Until then, a worker without `-Q` also took the events of the
workflow by mistake. Phase 11 adds `check_file` (§13.3).

Queue names and count are provisional. Avoid creating a queue for every
task type before workload measurements justify it.

### 8.1 Isolation

-   Separate worker pools for CPU/memory-heavy extraction from
    latency-sensitive notification tasks.
-   Configure concurrency based on memory, CPU, provider limits, and
    task duration.
-   Use queue routing so a long OCR task cannot occupy all workflow
    workers.
-   Consider separate deployments for workloads with different scaling
    or failure characteristics.
-   Apply provider rate limits for LLM, embedding, OCR, and notification
    APIs.

## 9. Workflow execution tasks

Celery tasks execute a bounded LangGraph run. Lifecycle graphs never execute in the FastAPI process.

### 9.1 Start workflow task

Conceptual task:

``` python
@celery_app.task
def start_complaint_workflow(event_id: str, workflow_id: str):
    # Validate event and workflow references.
    # Load authoritative complaint and workflow records.
    # Ensure workflow start is idempotent.
    # Execute graph until completion, interrupt, or controlled yield.
    # Persist execution result and checkpoint metadata.
    # Return.
    ...
```

This is illustrative, not final code.

### 9.2 Resume workflow task

Triggers include: - Admin approval/rejection persisted. - Assignment
decision persisted. - Technician completion/progress event persisted. -
Report review decision persisted. - Approved external input persisted.

The task should: 1. Load the event and workflow ID. 2. Deduplicate the
trigger. 3. Acquire execution coordination. 4. Load graph checkpoint. 5.
Load authoritative business state. 6. Verify the event is valid for the
current workflow stage. 7. Resume graph. 8. Persist result/checkpoint.
9. Release coordination. 10. Exit.

### 9.3 Human wait

When LangGraph interrupts for a human: - Checkpoint the graph. - Persist
workflow waiting status. - Persist the review request and notification
event. - Return from the task. - Do not sleep, poll, or hold a worker.

A decision later creates a new resume task.

### 9.4 Graph run limits

Set bounded execution policies: - Maximum wall-clock duration per
task. - Maximum node/step budget per execution where supported. -
Maximum retries per node/task. - LLM call timeout. - Tool timeout. -
Controlled yield for workflows that need more work than one execution
budget.

The exact limits should be based on operational testing and the graph
design.

## 10. Idempotency and duplicate delivery

Celery delivery can duplicate tasks. Workers can crash after a side
effect but before acknowledging completion. A task may be redelivered.

Therefore, task idempotency is mandatory.

### 10.1 Idempotency keys

Examples: - `event_id` for event-driven tasks. -
`workflow_id + trigger_event_id` for workflow resumption. -
`document_version_id + ingestion_stage` for ingestion. -
`notification_id` for message delivery. - `report_generation_id` for
report generation.

Use durable deduplication records or unique constraints where necessary.

### 10.2 Workflow concurrency

Prevent two workers from advancing the same workflow concurrently unless
the graph/execution model explicitly supports it.

Decision (ADR 0002): a database lease in `workflow_leases`, with an
expiry, a heartbeat, and a fencing token (Doc 06 §13). The worker checks
that it still holds the lease before recording a result. In Phase 7 the
fencing token is also passed into consequential use cases and checked in
the same transaction, so a worker that lost its lease cannot write.

A Redis lock alone should not be the sole correctness guarantee for a
consequential business transition. Database constraints and application
concurrency checks remain necessary.

## 11. Retry policy

Retries should distinguish transient from permanent failures.

### Transient examples

-   Broker/provider temporary outage.
-   Network timeout.
-   Rate limit with retry-after.
-   Temporary database connection failure.
-   Object storage transient error.
-   Model-provider overload.

### Permanent examples

-   Invalid file.
-   Unsupported format.
-   Unauthorized operation.
-   Invalid workflow event.
-   Missing required business data.
-   Domain conflict that requires human resolution.

### Retry design

-   Exponential backoff.
-   Jitter to prevent synchronized retry storms.
-   Respect provider retry-after.
-   Bound retry count.
-   Classify errors.
-   Persist attempt/error metadata.
-   Escalate exhausted tasks to operational recovery.
-   Ensure task retry is safe.

Built in Phase 7, Part A (ADR 0011): the transient errors are
`ServiceUnavailableError` (with `WORKFLOW_BUSY` and `WORKFLOW_LEASE_LOST`),
lost or refused database connections, a full pool, and timeouts. All others
are permanent. The workflow task tries transient errors again with an
exponential wait and jitter; the dispatcher's wait has jitter too (a random
value between half and all of it).

Do not retry an authorization failure by changing the identity or scope.
Do not blindly retry a mutation after an ambiguous timeout; first
reconcile using operation/idempotency IDs.

## 12. Acknowledgement and worker behavior

Celery acknowledgement configuration affects loss and duplicate behavior
and must be selected carefully.

Evaluate settings such as: - Late acknowledgement for tasks where
appropriate. - Worker-lost handling. - Prefetch limits. - Task time
limits. - Soft and hard limits. - Visibility/transport timeout
behavior. - Broker durability and persistence. - Queue routing and retry
semantics.

Settings for workflow tasks (Spike A, ADR 0002):

| Setting | Value | Why |
|---|---|---|
| `task_acks_late` | on | A dead worker's message stays available |
| `task_reject_on_worker_lost` | on | Same, for the prefork pool |
| `worker_prefetch_multiplier` | 1 | No long task holds other messages |
| `visibility_timeout` | above the task's hard time limit | A shorter value re-delivers tasks that still run; the 1-hour default delays recovery |
| `broker_connection_max_retries` | none | With the normal 100, workers and beat end after about 46 minutes without Redis (Phase 12, Part E) |
| `unacked_restore_interval` and its throttle | low | The defaults scan only about every 100 seconds |

Phase 4.5 uses the same settings for all tasks, with limits of 9 (soft) and 10
minutes (hard), and a visibility timeout of 15 minutes. Task results are not
stored. Tasks are not shared between Celery applications, so a test can never
run with the settings of the real one.

On Windows, idle Celery workers never run the restore scan, so a killed
worker's message returns only if another process restores it. This affects
local development only. The reconciler (§15) covers it in any case.

Proven in Phase 7, Part D (`tests/integration/proof/`, scenario 5): on Linux,
a dead prefork child's message comes back at once (`task_reject_on_worker_lost`),
and a dead solo worker's after the visibility timeout; on every platform the
reconciler sends the run on.

These settings are not a substitute for idempotency. Depending on the
broker and configuration, a worker crash can cause either redelivery or
lost work. Test the actual deployment behavior.

**On a server (Phase 12, Part I, ADR 0016)** each queue has one worker, in a container of its own: `general` with
`notifications` (2 tasks at the same time), `workflow` (2) and `ingestion` (1). `app/commands/start.py` has
their options, and a test fails when a queue has none. A worker that is stopped gets two minutes for its task. After
that it is ended, and the task comes back as after a crash.

### 12.1 Task time limits

-   Use soft limits to permit controlled cleanup where supported.
-   Hard limits prevent runaway tasks but may terminate processes
    abruptly.
-   Ensure external calls have their own timeouts.
-   Persist safe checkpoints before long/expensive stages where
    feasible.
-   Avoid task timeouts that can kill a worker while holding unreleased
    coordination.

## 13. Knowledge ingestion tasks

Ingestion stages may be orchestrated as: - One pipeline task for
simpler, bounded documents. - Separate stage tasks for large/complex
workloads. - A persisted ingestion job state machine if multi-stage
execution and recovery require it.

Do not introduce a second workflow engine unnecessarily. For a
straightforward pipeline, Celery task chaining/grouping may be enough.
For complex durable ingestion with many stages, explicit persisted job
state and stage transitions may be warranted.

Stage behavior (tasks stay thin, Doc 07 §3.1): 1. Validate file and job. 2. Extract content. 3. Normalize and enrich. 4. Chunk. 5. Generate embeddings. 6. Run quality
checks. 7. Publish atomically. 8. Record completion.

Each stage should be safe to retry or produce immutable stage artifacts
keyed by content/version.

**As built (Phase 10, Part B).** `check_document` (event `KnowledgeCheckRequested`, queue `ingestion`) scans a new file for viruses and then looks into it (Doc 07 §6.2). The message has only IDs.

- A worker claims the job for 11 minutes, longer than a task may run. After its death, the next one starts the check again. After five attempts the job is `failed` with `gave_up`.
- Nothing about the version changes before the end. Then the result, the job, the audit entry and the receipt of the event are saved in one transaction.
- When the database or the storage cannot be reached, the task is tried again. Every other failure ends the job with its problem, and an admin can check the file again.
- Every 10 minutes `resume_document_checks` asks again for checks and preparations that no event will start. Every hour `delete_rejected_documents` deletes files of rejected versions that are still there, and old work folders.

**As built (Phase 10, Part C).** `prepare_document` (event `KnowledgePreparationRequested`, queue `ingestion`) makes a checked version ready to be published. A good check asks for it by itself.

| Stage | Step | Saved after each step |
|---|---|---|
| `extracting` | Ten pages in a process of their own | The pages |
| `extracting` | Cutting the whole text | All chunks without vectors, in one transaction |
| `embedding` | 32 chunks | Their vectors |
| the end | The version points to the new chunks, and the earlier ones are deleted | Everything in one transaction, with the audit entry and the receipt |

- **Time.** After four minutes a task stops by itself and leaves the rest to a new event. So no task gets near the limit of ten minutes, and the check of another file gets its turn. Every task does at least one step.
- **Crashes.** The claim is three minutes and is renewed with each step. After that, the next worker goes on after the last step that was saved. Five starts without any progress end the job with `gave_up`.
- **Cancelling.** Revoking a version or changing its title, kind or models ends the open job with `cancelled`. A worker that still has it saves nothing any more, because it checks its claim in every transaction.
- **Locks** are always taken in the order document, version, job.

### 13.1 Setup imports

CSV imports of setup data (Doc 03 §4.17) run as two background tasks on the `general` queue. The message has only the IDs of the event, the organization, and the import. Validation and commit are separate steps, and the admin confirms in between (Doc 09 §26.6). The file as a whole (size, encoding, header, number of rows) is checked during the upload, so the admin hears of it at once.

**`validate_import`** (event `ImportUploaded`) moves the import from `uploaded` to `validating` to `validated`, and changes no business data.

- It reads the stored file. Per row it trims and normalizes values (emails lowercased, codes compared without case), and checks required values, formats, and duplicates within the file.
- Then it runs the same `save_...` function as the apply, in a transaction that nobody commits. So the check finds exactly what the apply will find.
- It writes `import_rows` and the counts, and remembers the state of each target record for the check below.

**`commit_import`** (event `ImportConfirmed`) runs only after the admin has confirmed.

- It works as that admin (ADR 0008). Before each batch it checks that they are still an active admin of the organization. If not, the import fails with `not_an_admin`, and the rows that were applied before stay.
- It applies `create` and `update` rows with one transaction per row, each with an audit event. The row itself is marked in the same transaction, so a crash and restart never applies a row twice.
- If the record has changed since the check, the row becomes an error (`CHANGED_SINCE_PREVIEW`) and nothing is overwritten.
- A failing row is marked `error` and the rest continue. At the end the import is `completed` or `completed_with_errors`, and an `import.committed` audit event is written. There is no notification (ADR 0008): the screen asks for the import itself.
- Only one `committing` import per organization and type at a time. Cancelling is possible before the commit starts, not during it.

**Workers that die, wait, or come twice.** Both tasks work in batches of 100 rows.

- A worker claims the import for two minutes, and again with each batch. Another worker that comes in the meantime leaves a new event for later, so somebody looks again if the first one has died.
- After each batch the progress is saved, and whoever comes next continues there.
- After four minutes a task stops by itself and leaves the rest to a new event. So no task gets near the time limit, and other work gets its turn.
- When the database is away, Celery tries again. After five starts without any progress the import fails with `gave_up`. The problem is saved on the import, not in `task_failures`.
- `resume_imports` (every 10 minutes) finds imports that have waited for more than 15 minutes without any event, and asks for them again.

**Expiry and purge.** `expire_imports` (hourly) marks checked imports that nobody committed within 7 days (`IMPORT_EXPIRY_DAYS`) as `expired`. The API says so even before. `purge_import_data` (hourly) deletes the uploaded file, its name and the rows 30 days after the end (`IMPORT_RETENTION_DAYS`). Counts and audit events stay (Doc 11 §17.2). Imports never send invitations.

### 13.2 Unused photos and files

Uploads run in the request, not in Celery (Doc 09 §12.4). The virus scan (§13.3) and the cleanup are tasks.

`discard_unused_files` (hourly, at minute 40) finds, 200 at a time until none are left:

- drafts that no form used within `UNUSED_FILE_HOURS` (24),
- uploads that stayed `pending` for more than an hour, because the request broke off and was not repeated,
- rows that an earlier run marked `rejected` but could not finish.

For each one it locks the row and checks again, because a form may have used the draft a moment before. It marks the row `rejected`, deletes the file and its preview, and then deletes the row, with the audit event `evidence.discarded`. A run that dies in between leaves a `rejected` row, which the next run finishes. Deleting a file that is gone already is no error, so two runs at once do no harm. A repeat of the upload with the same key after that is `409 UPLOAD_EXPIRED`. Drafts that are being checked or were refused count as drafts too.

### 13.3 The virus scan of photos and files

**As built (Phase 11, Part A).** An upload of a PDF ends in the state `checking` and saves the event `EvidenceCheckRequested`. `check_file` (queue `ingestion`) scans the file. Then it is `available`, or `refused` with its content deleted, and the audit log has `evidence.checked` or `evidence.refused`. Photos need no scan (Doc 11 §9.4).

- There is no claim. A scan changes nothing before its end, so it may run twice. The end locks the row and saves only if the file is still `checking`.
- If the scanner does not give a clear answer, the file stays `checking`, and the task counts as done. A scan with ClamAV has 240 seconds for everything. While ClamAV loads new signatures, a scan waits, usually once a day for less than half a minute (ADR 0016).
- `resume_file_checks` (every 10 minutes) asks again for files that no event will start: 15 minutes after the upload, 30 minutes after the first scan, and then each time after twice as long, up to 6 hours.

## 14. Notifications

**As built (Phase 11, Part C, ADR 0015).** Notifications in the app need no task and no event. The use case writes them in the transaction of the change, as it does with the cards of the chat. So nobody hears of a change that was rolled back, an event that comes twice makes no second one, and each event keeps its one consumer (ADR 0011, decision 30). `delete_old_notifications` (hourly, at minute 45) deletes them after 90 days, 1,000 at a time.

| Who | Hears of |
|---|---|
| Customer: all active contacts of the customer account | complaint accepted or not accepted, a question, technician assigned, work started, work finished with "Is it fixed?", closed automatically, cancelled by us, request to cancel refused, reopening refused |
| Technician of the job | new job, job cancelled, job taken away, report came back, something is missing in the report |
| All active admins | new complaint, a technician to choose, a report to check, a request to cancel, a reopening, a blocker, complaint completed |

Nobody hears of their own action. A step of the workflow is nobody's own action, so the admin who approved a complaint is told to choose a technician.

**Emails** are built in Part D (§14.4). Fewer things go out by email than are in the app:

| Who | Gets an email about |
|---|---|
| Customer: only the person who reported the problem | complaint not accepted, a question and its reminder, "Is it fixed?" and its reminder, closed automatically, cancelled by us, request to cancel refused, reopening refused |
| Technician of the job | new job, job cancelled, job taken away, report came back |
| All active admins | only a new complaint with a safety risk |

The rest of this section is the general plan for messages outside the app.

Notification tasks should be decoupled from the business transaction.

Recommended flow: 1. Application operation commits business state and
notification/outbox event. 2. Dispatcher enqueues notification task. 3.
Worker loads notification payload and recipient policy. 4. Worker sends
through provider. 5. Provider result is persisted. 6. Retry transient
failures. 7. Permanent failures are surfaced and handled according to
policy.

A notification failure must not roll back a complaint approval or
technician assignment that has already committed.

Track: - Notification ID. - Recipient reference. - Channel. -
Template/version. - Provider message ID. - Status. - Attempts. - Last
error. - Delivery timestamps.

Avoid sending sensitive complaint details through channels that do not
support appropriate privacy controls.

### 14.1 Chat-linked notifications and information requests

Outbox events that drive chat-visible work: `ApprovalRequested` (also for
an assignment review), `AssignmentConfirmed`, `WorkStarted`,
`WorkOrderCompleted`,
`InformationRequested`, `InformationRequestAnswered`,
`InformationRequestCancelled` (Phase 7, Part B), and
`ComplaintCompleted`, `ComplaintCancelled`, `ComplaintReopened` (§14.3).
As built, notifications are saved together with the change itself, so
`ApprovalRequested`, `WorkStarted`, `ComplaintCompleted` and
`CancellationRejected` have no receiver (§6.3).

Since Phase 7, Part B these events go to the `workflow` queue, and each type has
one consumer (ADR 0011, decision 30). The notifications in the app therefore use
no event: the use case writes them. `InformationRequested` of an admin's decision carries the question's
`kind`, and `InformationRequestAnswered` and `InformationRequestCancelled` carry
`work_order_id`, so that the router can find the wait without a query.

**Notification payloads carry IDs and a route only**, never sensitive
text: the notification type and the entity references. In the app, a click
opens the page of the complaint, job, or review, which has a button to the chat
(ADR 0015, decision 46). Access is checked server-side when the page is opened.

**Cards.** All cards are posted by the use case, in the same transaction as
the change that they show (ADR 0009, decision 19). No outbox handler posts a
card. Information requests go to the person who was asked. `status_update`
cards go to customers: approved, not accepted, technician assigned, work
started, looking for another technician, completed, reopened, not reopened,
cancelled, and the request to cancel. Only conversations that exist get one
(Doc 03 §4.4). Admin-addressed items are not copied into chats; they appear as
live pinned cards. A technician gets only questions in the chat; a new or
cancelled job is a notification.

**Reminders** (built in Phase 11, Part D). `send_information_request_reminders` (every hour) reminds
a customer once of an open question, after 3 days. A question "Is it fixed?" follows §14.3. The reminder
is a notification, and an email for the person who reported the problem. It is saved while the question is
locked, so there is no second one and none after the answer. Technicians get none. Escalation to an
admin and expiry are open policy decisions; no automatic cancellation in the MVP.

### 14.2 Invitation emails

Clerk sends the invitation email, but FieldOps owns the invitation record and its status (Doc 04 §5). The flow follows the outbox pattern.

- `InviteUsers` saves the invitation (`pending_send`) and an `InvitationRequested` outbox event in one transaction. The handler queues `send_invitation(invitation_id)` on the `notifications` queue.
- `send_invitation` skips an invitation that is not waiting to be sent, so duplicate delivery is harmless. It calls Clerk's invitation API and then marks the invitation `sent` with its sent and expiry times. If the outcome is unclear (a timeout), it checks Clerk for an invitation to that email before it retries (Doc 09 §19). A permanent error (for example, an invalid email) marks the invitation `failed` with an error class; a transient error is tried again with growing waits, for about an hour. Then the invitation is `failed` too.
- A retry is a new outbox event that becomes available later, and not a waiting Celery task. So nothing is lost when the broker restarts.
- Only one worker at a time sends an invitation: it claims the invitation for two minutes (Doc 03 §4.17). It saves the result only while it holds the claim and the invitation still waits to be sent. So a late answer never overwrites a revocation, and a Clerk invitation that was created in the meantime is cancelled.
- Resend raises the resend count and queues a new send. The number of the send is in the metadata of the Clerk invitation. So the worker knows which open invitation is an old one that it must cancel, and which one is its own after an unclear outcome.
- Clerk allows 100 new invitations per hour for the whole application. When it answers 429, the worker waits as long as it says. This does not count as a failed attempt, so with many people the last emails go out hours later.
- The regular task `resume_invitations` (every 10 minutes) finds invitations that have waited for a long time without any event, for example after a crash, and asks for them again.
- Revoke marks the invitation `revoked` and queues `revoke_clerk_invitation`, best effort.
- The Beat task `expire_invitations` (hourly) marks `sent` invitations past their expiry as `expired`.
- Bulk invites are queued one task per invitation. Inviting and resending are limited to 500 per hour and organization (`INVITATIONS_PER_HOUR`).
- Failed and expired invitations show in the Invitations screen and the setup status (Doc 09 §26.7). They do not trigger push notifications.

### 14.3 Closing-the-loop tasks and handlers

**Events and handlers.** New outbox events: `ComplaintCompleted`, `ComplaintCancelled`, and `ComplaintReopened`. Cancellation requests and reopen reviews use the existing `ApprovalRequested` event.

- `ComplaintCompleted` (customer confirmed, or automatic close) ends the workflow run. The admins' notification and the customer's status card came with the change (§14).
- `ComplaintCancelled` runs `cancel_workflow_run`, which marks the run `cancelled` so it is never resumed (Doc 06 §15). The technician's notification, if there is one, and the status card came with the change. Admins get no notification of a cancellation. Pinned cards are never saved.
- `ComplaintReopened` runs `start_workflow_run` for run N+1 on the `workflow` queue, idempotent by complaint and run number (Doc 06 §9). Admins see the reopen review as a pinned card, and get a notification with the change.

**Scheduled task `close_unconfirmed_complaints`** (Beat; suggested hourly). It finds `resolution_confirmation` requests that are still `open` and past their due date, and calls `CompleteComplaintByTimeout` for each one in its own transaction (Doc 02 §2.30). A request that was already answered or expired is skipped, so reruns are safe. A race with a customer's answer is settled by the row lock and the status check (Doc 03 §9). Failures are logged, and the next run tries them again.

The command `close-unconfirmed` does the same job by hand. It goes through all organizations as a system actor with only `complaint:auto_close`. A complaint that fails does not stop the others, and the command then ends with exit code 1.

**Reminder.** `send_information_request_reminders` sends one reminder for a `resolution_confirmation` request at `confirmation_reminder_days` (default 3) after it was created. The reminder text states the date the complaint will close automatically. Other request kinds keep the reminder rules in §14.1.

**Closing message.** The status card for an automatic close says that the complaint was closed because nobody answered in time, and states the reopen deadline as long as it can be reopened.

### 14.4 Emails about notifications

Built in Phase 11, Part D (ADR 0015, decisions 51 to 65). Resend sends them, called with `httpx`.

- The use case saves the notification, the email (`pending`) and an `EmailRequested` event in one transaction. The handler queues `send_email` on the `notifications` queue.
- `send_email` works in three steps. A short transaction checks everything again, claims the email for two minutes, and notes that it may be sent from now on. Then the provider is asked, without an open transaction. Another transaction saves the answer.
- **Checked again:** the person is active and has the role, the customer account, or the job; they want emails; the address is allowed; and the news is still true. For example, the question is still open. If not, the email is `skipped`.
- **Only one email.** Every attempt has the same `Idempotency-Key`, `notification-email/{id}/{send_number}`. Resend keeps a key for 24 hours and sends one email for it. After 23 hours without a clear answer the email is `failed`, and only an admin can send it again.

| Answer | What happens |
|---|---|
| 2xx | `sent` |
| No connection | Tried again: 8 attempts, with waits from 30 seconds to 30 minutes |
| Timeout, 5xx, 408, or "still sending" (409) | The same, and it is noted that the email may have been sent |
| 429 | Waits as long as `Retry-After` says, at most an hour, or a minute without it. Not counted as an attempt |
| "Key used with another text" (409) | `failed` at once, as one that may have arrived. "Send again" uses a new key (ADR 0016) |
| Every other error | `failed` at once |

- An email that has waited for 3 days is `failed` and not sent any more.
- Proven with real processes (`tests/integration/proof/`, scenario 15): a worker that is killed before or after the provider has the email, a provider that is silent or down, and Redis that is away.
- A retry is a new outbox event that becomes available later, as with invitations.
- `resume_emails` (every 10 minutes) finds emails that have waited for 15 minutes without any event, for example after a crash, and asks for them again.
- Failed emails are in the setup of the admins, with "Send again" (Doc 09 §28.2).
- **Settings:** `EMAIL_SENDER` (`off` by default, or `resend`), `RESEND_API_KEY`, `EMAIL_FROM`, `EMAIL_ONLY_TO`. When the list has addresses, nobody else gets an email. Without a list, development sends to nobody. Addresses of example.com, .org and .net never get one.

## 15. Celery Beat and scheduled work

Celery Beat is used for periodic dispatch/maintenance, not as a
substitute for event-driven workflow resumption.

Possible periodic tasks: - Outbox dispatch. - Stale workflow
detection. - Recovery task dispatch. - Notification retry scan. -
Expired document status scan. - Temporary artifact cleanup. -
Operational metrics aggregation. - Invitation expiry (`expire_invitations`).
- Import expiry and purge (`purge_import_data`). - Automatic close of
unconfirmed complaints (`close_unconfirmed_complaints`).

Built in Phase 4.5: `close_unconfirmed_complaints`, `expire_invitations`,
`expire_imports`, `purge_import_data`, and `discard_unused_files` (§13.2)
every hour, and `resume_invitations` and `resume_imports` every 10 minutes. The schedule is in
`app/workers/jobs.py`. Beat keeps no file, because each task looks for records
that still need it, so a missed or doubled run does no harm.

Built in Phase 5: `delete_old_run_events` every hour. It deletes the events of
answers that ended more than 24 hours ago (Doc 03 §4.4).

Built in Phase 11: `resume_file_checks` (§13.3) and `resume_emails` (§14.4) every 10 minutes, and
`delete_old_notifications` (§14) and `send_information_request_reminders` (§14.1) every hour.

Built in Phase 12, Part F: `resend_lost_events` every 10 minutes (Doc 06 §14). It is only for
the events of the workflow. The others have records that wait, and the jobs `resume_...` look for
those.

Built in Phase 12, Part G (ADR 0016), on `general`:

- `delete_old_data` every hour, for at most 4 minutes. It counts what is older than it may be (Doc 03 §12), and deletes it when
  somebody has switched it on. It takes the lock of backups and migrations, so it never runs next to one of them. It stops
  when the clock looks wrong or when much more is due than usual, and the state says so (`deletion_stopped`).
- `finish_erasures` every 10 minutes. It goes on with deletions on request that broke off, and deletes the account and the
  invitations at Clerk, until it has worked (`erasure_open`).

**When Redis is away for a moment (Phase 12, Part H, ADR 0016).** A worker connects again and goes on. With kombu 5.7 it
ended itself in 1 of 20 cases, when it still held a message of the lost connection. `app/workers/connection.py` prevents
that. The same message can then come a second time, as after every loss, and changes nothing.

**Backups have no task here.** They have a program of their own, `backup --watch` (ADR 0016).
Beat and the workers can be away exactly when a backup matters, and no worker needs the key.

**Answers in the chat are not Celery tasks** (ADR 0009). They work in threads of
the API process, 8 at once, because a person waits for each word. When the API
stops, its runs become `interrupted`, and the person can try again.

**Workflow reconciler** (Phase 7). It finds runs whose
lease expired while the checkpoint still has a next step, and writes a
`WorkflowRecover` outbox event. The executor continues them through its
`recovered` path (Doc 06 §13). This way recovery does not depend on broker
redelivery alone.

**Stale task sweep** (Phase 7). A dead worker leaves its task record in
`running`. A periodic task marks such records as failed once they are past
the hard time limit.

**Built in Phase 7, Part D** (ADR 0011), on `general`:

-   `reconcile_workflows` every minute. A run is stalled when it is
    `pending` or `running`, has no live lease, and has not changed for
    `WORKFLOW_STALL_SECONDS` (300, longer than the retries of one task). For
    each, in one transaction, it writes a `WorkflowRecover` event and counts
    the try in `recover_count`, at most `WORKFLOW_RECOVER_LIMIT` (3) times.
    It does not read the checkpoint: the executor's `recover` handling does
    what the checkpoint shows (Doc 06 §13.2). Progress resets the count.
-   `sweep_stalled_workflows` every 10 minutes. The task record here is the
    run itself (there is no table of tasks): a stalled run whose tries are
    used up, and whose last try is longer ago than the hard time limit, is
    marked `failed` with `STALLED`, and saved in `task_failures`.
-   `delete_old_checkpoints` every hour: the checkpoints of runs that were
    completed or cancelled `CHECKPOINT_RETENTION_DAYS` (30) ago; then
    `checkpoints_deleted_at`. Failed runs keep theirs.

The commands for people are in Doc 06 §15.

**Built in Phase 12, Part E** (ADR 0016): every minute one small task for each queue
(`<queue>.give_sign`), as a sign of life of its worker (§19). Beat itself signs too, and at
its start writes down which regular jobs to expect.

### Scheduler considerations

-   Run a single authoritative Beat instance per schedule unless a safe
    HA strategy is implemented.
-   Ensure scheduled tasks are idempotent.
-   Use database-backed claims/leases to prevent overlapping runs.
-   Keep schedule definitions in code/configuration with controlled
    deployment.
-   Avoid creating unbounded periodic tasks dynamically.

## 16. Failure handling and recovery

  ---------------------------------------------------------------------
  Failure                            Expected handling
  ---------------------------------- ----------------------------------
  Worker crash                       Broker redelivery according to
                                     configuration; idempotent task
                                     execution; the reconciler picks up
                                     runs that were never redelivered

  Broker unavailable                 Outbox remains pending; dispatcher
                                     retries

  Duplicate task                     Deduplicate or safely execute
                                     idempotently

  Database unavailable               Retry transiently; no claim of
                                     success

  LLM provider failure               Bounded retry; workflow remains
                                     recoverable

  OCR/embedding failure              Retry stage or mark ingestion
                                     failed

  Notification provider failure      Retry notification independently

  Task retries exhausted             Persist failed status and
                                     alert/recovery queue

  Unknown mutation outcome           Reconcile operation ID before
                                     retry

  Workflow execution lock expires    Safe takeover after checking
                                     checkpoint/current state

  Redis has lost its messages        Events without a receipt are sent
                                     again after 30 minutes; imports,
                                     emails, invitations, documents and
                                     files are found by their records

  Database restored from a backup    Redis must be empty; events that were
                                     with a worker are sent again; emails
                                     and invitations are held until
                                     ``restore finish`` (Doc 11 §15)

  Stale event                        Validate against current business
                                     state and ignore/reconcile

  Poison task                        Quarantine/failure record and
                                     alert; avoid infinite retries
  ---------------------------------------------------------------------

Celery's exhausted-retry state is not a business recovery plan. Store
enough durable state for operators or recovery processes to determine
what happened.

## 17. Dead-letter and failed-task handling

A dead-letter mechanism may be implemented using broker routing, a
failed-task queue, or a durable task/job table depending on broker and
deployment configuration.

The architecture must provide: - Failed task/event ID. - Task name and
payload reference. - Error classification and sanitized message. - Retry
count. - Related workflow/document/notification ID. - Correlation ID. -
Failure time. - Recovery status. - Operator action/audit if manually
retried.

Do not store sensitive full payloads in a broadly accessible failure queue. From Phase 7, failed tasks are persisted in `task_failures` (Doc 03 §4.15) with IDs only.

Built in Phase 7, Part A (ADR 0011): every task that fails for good, and every
outbox event that the dispatcher gives up on, adds a row, or counts up the
`attempts` of the open row with the same key (the task name and the reference).
The reference may hold only `event_id`, `event_type`, `record_id`, `run_id`,
`workflow_id`, `complaint_id`, and `task_id`. Saving it never makes the task
fail. Since Part D, `workflows stalled` shows the open rows, `recover` and
`retry-event` resolve the rows they make obsolete, and `dismiss-failure` marks
one as ignored; each is audited with the operator's reason (Doc 06 §15).

## 18. Security

-   Workers use least-privilege service credentials.
-   Task messages contain references and minimal data.
-   Validate task payload schema/version.
-   Reload and authorize business records in the application layer.
-   Never trust task arguments as proof of user identity or permission.
-   Do not pass user access tokens through queues.
-   Protect broker credentials and TLS where applicable.
-   Restrict queue access and worker deployment permissions.
-   Separate sensitive workloads and data scopes where needed.
-   Redact sensitive data from logs and task monitoring.
-   Use controlled secret management for provider credentials.

System-initiated tasks should use explicit service/system actor context
and a reason, not an implicit superuser identity.

## 19. Observability and operations

Track: - Queue depth and queue age. - Task throughput. - Task duration
percentiles. - Worker health and utilization. - Retry rates. -
Failure/exhaustion counts. - Broker connection and delivery health. -
Outbox backlog and age. - Workflow dispatch/resume lag. - Ingestion
stage latency. - Notification delivery latency. - Duplicate task/event
rate. - Stale workflow and task count.

Every task should include correlation metadata and structured logs: -
`task_id` - `event_id` - `workflow_id` - `complaint_id` -
`document_job_id` - `notification_id` - `correlation_id` - queue/task
name - attempt number

Avoid logging secrets, tokens, or unrestricted user/document content.

**As built (Phase 12, Part E, ADR 0016).** Celery's own lines about tasks are off, because they
hold the text of an error. Ours have the task, its ID, the event, the record, the
organization, the attempt, and the ID of the request that the work goes back to. A regular job
writes nothing when it works.

`python -m app.commands state` shows how everything is, and `GET /health/background` one word of
it. The alerts with their numbers are in `app/application/background_state.py`, and what to
do first is in `guides/when-something-is-wrong.md`. Signs of life are rows in the database (Doc 03
§4.15), so that a Redis that is away does not make everything look dead:

| Who | How | Too old |
|---|---|---|
| Dispatcher, beat | Each writes its row while it works | 2 and 3 minutes |
| Workers of a queue | At the start and the end of every task, and beat sends one each minute | 5 minutes, `ingestion` 12 and 30 |
| Virus scanner | The worker of `ingestion` asks it every minute | 12 minutes |
| A regular job | At the end of a good run | Three missed runs |

Not measured: throughput, percentiles, and whether one of several workers of the same queue has
stopped. There is no Prometheus and no Grafana.

## 20. Testing strategy

### Unit tests

-   Task argument validation.
-   Retry classification.
-   Idempotency-key generation.
-   Outbox state transitions.
-   Stage logic.

### Integration tests

-   Outbox dispatch.
-   Broker enqueue and worker execution.
-   Duplicate event/task delivery.
-   Worker crash and redelivery behavior.
-   Retry/backoff behavior.
-   Notification failure/retry.
-   Ingestion stage recovery.
-   Workflow start/resume.
-   Concurrency coordination.
-   Task exhaustion and recovery.

### Failure injection

Simulate: - DB commit followed by broker outage. - Broker publish
followed by dispatcher crash before marking dispatched. - Worker crash
after side effect but before acknowledgement. - Provider timeout with
unknown outcome. - Duplicate approval/resume events. - Redis restart. -
Checkpointer unavailable. - OCR/embedding provider rate limits. -
Long-running task exceeding configured limits.

Tests should verify authoritative database state, not merely task return
values.

### Early validation

The failure-injection list above is also the base of Spike A (Doc 12
Phase 0.5): the same cases run early, on a throwaway prototype, before the
real workers are built (Doc 06 §13.1). They are rebuilt as permanent tests
in Doc 12 Phase 7.

## 21. Proposed module organization

Built in Phase 4.5: `workers/celery_app.py` (settings, tasks, schedule),
`workers/jobs.py` (what each task does, its queue, and its message), and
`workers/publisher.py` (from the outbox to Celery). The dispatcher itself is in
`infrastructure/outbox/`. `devtools.try_it` runs the same jobs without Celery.
The folders below follow when there are enough tasks to need them.

Illustrative:

``` text
app/
  workers/                 # canonical location (Doc 02 §2.9)
    celery_app.py
    config.py
    routing.py
    tasks/
      workflow.py
      ingestion.py
      notifications.py
      reports.py
      maintenance.py
    dispatch/
      outbox_dispatcher.py
      event_handlers.py
    scheduling/
      beat_schedule.py
    recovery/
      failed_tasks.py
      stale_workflows.py
    monitoring/
      metrics.py
      logging.py
  infrastructure/
    outbox/                # outbox table access
    checkpointing/         # LangGraph checkpointer factory (Doc 06)
```

Application use cases and domain rules remain in their own modules.
Celery tasks are thin execution adapters.

## 22. Architectural decisions

  ---------------------------------------------------------------------
  Decision                           Rationale
  ---------------------------------- ----------------------------------
  Celery for background execution    Mature task execution and queueing
                                     infrastructure

  Redis broker initially             Reuse existing infrastructure and
                                     operational simplicity

  PostgreSQL-backed outbox           Reliable dispatch across DB/broker
                                     failure boundary

  Small workload-separated queue set Avoid expensive workloads starving
                                     latency-sensitive work

  Celery executes bounded LangGraph  Separate execution resources from
  runs                               workflow state

  No worker waits for humans         Release resources during long
                                     approval/work periods

  Idempotency and deduplication      Safe against retries and duplicate
                                     delivery

  Application services own mutations Consistent business rules and
                                     authorization

  Small ID-based task payloads       Reduce stale data, leakage, and
                                     message size

  Explicit retry classification      Avoid retry storms and pointless
                                     retries

  Durable failed-task records        Operational recovery after retries
                                     are exhausted

  Beat for maintenance, events for   Avoid unnecessary polling
  workflow progression               

  Separate worker profiles           Scale and isolate CPU-heavy,
                                     I/O-heavy, and workflow workloads

  Imports validate, then commit      Admins see changes before they
                                     happen; bad rows are reported,
                                     not applied

  Complaints close by confirmation   The customer confirms, or the system
  or timeout                         closes after a quiet period; a
                                     reopen starts a new workflow run
  ---------------------------------------------------------------------

## 23. Decisions intentionally left open

-   Redis broker topology, persistence, HA, and failover.
-   Queue names/count and worker deployment sizing.
-   Exact retry counts and backoff values.
-   Outbox polling interval.
-   Task time limits and execution budgets.
-   Ingestion pipeline task granularity.
-   Failed-task/dead-letter implementation.
-   Celery Beat HA strategy.
-   Notification provider and rate limits.
-   Metrics/tracing stack.
-   Recovery/operator tooling.
-   Production deployment topology.

## 24. Summary

Celery is FieldOps AI's asynchronous execution layer. It runs bounded
tasks for workflow execution, document ingestion, notifications, report
artifacts, and scheduled maintenance. It does not own business lifecycle
state or replace LangGraph.

Reliable dispatch uses a transactional outbox. Task execution assumes
duplicate delivery and retries, so mutations are idempotent and business
operations are delegated to application services. Human waits persist
workflow state and release workers. PostgreSQL remains authoritative,
Redis transports task messages, and LangGraph checkpoints durable
workflow progress.

This architecture allows FieldOps AI to scale asynchronous work while
remaining recoverable under failures and avoiding hidden state inside
long-lived workers.
