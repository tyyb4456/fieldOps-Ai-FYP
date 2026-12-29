# 06 --- LangGraph Workflow and State Design

## 1. Purpose

This document defines how FieldOps AI orchestrates the
complaint-to-service lifecycle using LangGraph. It covers workflow
boundaries, graph structure, durable state, node responsibilities, human
interrupts, resumption, failure handling, and consistency with the
application/database architecture.

The workflow must survive long human waits, process restarts, retries,
and partial failures. It must not depend on a running HTTP request, a
continuously occupied Celery worker, or an LLM remembering the previous
steps.

## 2. Architectural separation

FieldOps AI has three related but distinct concerns:

  -----------------------------------------------------------------------
  Concern                 Owner                   Responsibility
  ----------------------- ----------------------- -----------------------
  Conversational          Chat service +          Understand messages,
  interaction             LangChain agent runtime clarify, use allowed
                                                  tools, respond
                                                  naturally

  Business operations and Application/domain +    Validate operations,
  truth                   PostgreSQL              authorize actors,
                                                  persist records,
                                                  enforce invariants

  Durable orchestration   LangGraph               Coordinate steps,
                                                  maintain workflow
                                                  checkpoints,
                                                  pause/resume, route
                                                  execution
  -----------------------------------------------------------------------

LangGraph is an orchestration engine. It is not a replacement for domain
logic, the database, authentication, authorization, or the chat agent.

### 2.1 Chat agent versus lifecycle graph

The customer chat agent is not necessarily running the entire lifecycle
graph on every message.

-   Chat turns are handled by the conversation service and configured
    LangChain agent.
-   Complaint creation is a tool call into an application use case.
-   A successful complaint creation starts or advances a durable
    complaint workflow.
-   The lifecycle graph executes its steps, invokes bounded AI
    capabilities where useful, and pauses at human decision boundaries.
-   Later chat messages can read workflow/business status and, when
    appropriate, provide information to a workflow that is waiting for
    input.

This prevents a chat request from becoming a long-running service
process.

### 2.2 Conversations across the lifecycle

The lifecycle graph is complaint-centric and independent of any one chat conversation. A complaint can be discussed in separate customer, admin, and technician conversations while the same durable workflow (one run at a time) coordinates its progression.

-   **Admin review.** At a review boundary the graph interrupts and releases the worker (§6). The admin uses an authorized Admin Agent conversation, an explicit UI action, or both, to inspect context and decide. The application use case validates and persists the decision with audit and an outbox event, and a resume task then reloads the authoritative decision and the checkpoint. The Admin Agent never resumes or modifies the graph directly. Persisted decision events are the bridge.
-   **Technician.** After assignment, the technician uses a role-scoped conversation linked to the work order and complaint. The Technician Agent loads authorized job context, retrieves knowledge, and records observations and evidence through application tools. Those updates are persisted business records and events, and a relevant event can resume the lifecycle to validate completion or continue. The graph does not assume the technician's chat text is verified operational evidence.
-   **Customer status and support.** Customer conversations can continue while the workflow is active or waiting. The Customer Agent reads customer-authorized status from backend records and explains it. It does not run the lifecycle graph for every status question.
-   **General conversations.** General Admin and Technician conversations never need a lifecycle graph to answer operational questions. A count of pending approvals, a list of overdue complaints, or today's assigned jobs comes from scoped query services, and no graph starts or resumes. If a technician reports a blocker on a specific work order, the use case persists it and may emit an event that resumes the relevant orchestration, if policy defines one. Do not create a lifecycle graph per general chat, or make the graph responsible for arbitrary operational queries.
-   **Triggers.** A workflow is invoked by defined business events or explicit workflow use cases, never by the presence of a chat message. A general conversation may discuss several records without changing any of their lifecycle states.
-   **Separate identifiers.** Conversation IDs, optional agent checkpoint thread IDs, and lifecycle workflow IDs are distinct. Several conversations can reference one complaint or work order, but conversation messages and agent state never become workflow state. PostgreSQL business records stay authoritative, and the lifecycle checkpointer stores orchestration progress.
-   **Workflow-invoked AI.** Workflow nodes may call bounded AI capabilities (investigation, recommendation support, report drafting). The graph initiates these calls and they return structured, validated outputs. They are not interactive chat agents and do not replace the role-specific conversational agents.

## 3. Workflow boundary and lifecycle

The initial lifecycle is complaint-centric. Each complaint has a durable
workflow instance, using a stable workflow identifier linked to the
complaint record.

### High-level flow

``` mermaid
flowchart TD
    A[Complaint created by application use case<br/>complaint + review request + outbox event] --> B[Start workflow]
    B --> C[Verify admin review request]
    C --> D[Wait for complaint decision]
    D --> E{Decision}
    E -->|Rejected| F[Load decision and persist outcome notification]
    F --> G[Notify customer]
    G --> Z[End]
    E -->|Request changes| RC[Notify customer and wait for information]
    RC --> C

    E -->|Approved| WO[Create work order]
    WO --> H[Technical investigation]
    H --> I[Generate technician recommendation]
    I --> J[Prepare assignment review]
    J --> K[Wait for assignment decision]
    K --> L{Decision}
    L -->|Rejected, under retry cap| M[Record feedback]
    M --> I
    L -->|Rejected, retry cap reached| MA[Escalate: admin selects technician manually]
    MA --> K
    L -->|Approved| N[Load committed assignment]
    N --> O[Notify technician and customer]
    O --> P[Technician work]
    P --> Q[Collect completion information]
    Q --> R{Information complete?}
    R -->|No| S[Request missing information]
    S --> P
    R -->|Yes| T[Generate completion report draft]
    T --> U[Admin review if required]
    U --> V{Report decision}
    V -->|Needs changes| W[Request corrections]
    W --> P
    V -->|Accepted| X[Finalize job]
    X --> Y[Notify customer]
    Y --> Z
```

The exact finalization and report-review policy are domain decisions.
The graph supports the review step if required, but the business rules
must specify which fields, evidence, or conditions are mandatory.

## 4. Workflow lifecycle states

Workflow state is a technical execution state. Complaint/work-order
status is business state. They are related but should not be conflated.

Illustrative workflow execution statuses:

-   `running`
-   `waiting_for_human`
-   `waiting_for_external_input`
-   `retry_scheduled` (managed by execution infrastructure, not
    necessarily a graph state)
-   `completed`
-   `failed`
-   `cancelled`

Canonical business statuses are defined in Document 03 §4.6 (complaint,
work order, assignment, and approval-request vocabularies). They are
lowercase, there is no draft state, and the workflow never invents its
own. The database/domain model owns the values and valid transitions;
the workflow only requests transitions through application use cases.

## 5. Graph design

Use a graph with explicit nodes and conditional routing. Nodes should
perform one meaningful step, and should delegate business mutations to
application use cases.

### 5.1 Proposed nodes

| Node | Responsibility | Side effects? |
|------|----------------|---------------|
| `load_complaint_context` | Load complaint and workflow context from authoritative records | No |
| `verify_review_request` | Verify the complaint-review request created by `CreateComplaint` (idempotent get-or-create as a safety net); build the review summary | Idempotent; never overwrites a decision |
| `await_complaint_decision` | Interrupt and wait for the persisted decision | No business mutation before interrupt |
| `load_complaint_decision` | Reload the decision persisted by the approval use case, check it applies to the current review version, and route | No (read-only) |
| `request_customer_information` | Wait for the customer's answer to the information request created by the admin's request-changes decision; on `InformationRequestAnswered`, load the response and reopen review as a new version | Interrupt; reads only |
| `notify_complaint_outcome` | Create notification/outbox event | Yes, idempotent |
| `create_work_order` | Create the work order through the `CreateWorkOrder` use case | Yes, idempotent |
| `investigate_complaint` | Run a bounded `create_agent` loop that calls the retrieval tool (Doc 07 §10.6) and returns evidence-cited findings; validate citations | Persists an investigation report, only after validation |
| `recommend_technician` | Propose suitable candidates with reasons (from the backend-filtered eligible set) | Persists a recommendation; no assignment mutation |
| `prepare_assignment_review` | Create the assignment review request and present the recommendation | Yes, idempotent |
| `await_assignment_decision` | Pause for admin approval, rejection, or alternative selection | No business mutation before interrupt |
| `load_assignment_decision` | Reload the decision and the committed assignment (created by the decision use case after an eligibility re-check) and route | No (read-only) |
| `escalate_manual_assignment` | Not built: `prepare_assignment_review` marks the review `manual_selection` after the cap (§5.5) | — |
| `notify_assignment` | Notify technician/customer after confirmed assignment | Outbox-based side effect |
| `await_work_completion` | Wait for technician actions or external completion event | Interrupt/wait node or graph suspension |
| `validate_completion_details` | Validate required completion data/evidence | No or validation artifact |
| `request_missing_completion_data` | Create the completion-details information request through `CreateInformationRequest` (idempotent), then wait; on `InformationRequestAnswered`, load the response and re-run validation | Idempotent use case, then interrupt |
| `generate_completion_report` | Generate report draft from persisted facts/evidence | Draft artifact persistence |
| `await_report_review` | Admin review if product policy requires it | Interrupt |
| `finalize_work_order` | Apply final domain transition: work order `completed`, complaint `awaiting_customer_confirmation`, and the `resolution_confirmation` information request, all in one transaction (ADR 0006) | Yes, idempotent |
| `request_customer_confirmation` | End the run. `finalize_work_order` has already created the request, and the run does not wait for the answer (§5.4) | No |
| `handle_failure` | Route known terminal failures to safe handling/alerting | Controlled side effects |

**Agent loops inside nodes.** `investigate_complaint` is the only node
that runs an agent loop. It has caps on searches, tool time, and total
run time. On retry or resume the node reruns the agent from scratch and
persists only the validated report through the use case; the agent's
intermediate messages and tool results are never the source of truth
(they may be logged for observability).

**Await nodes check the database first.** A decision or answer can be
committed before the graph reaches its interrupt, for example when an
admin decides before `ComplaintCreated` is processed. The wake event then
finds nothing to resume, and a graph that interrupts anyway waits forever.
So every node that waits first looks for a stored decision or answer, and
calls `interrupt()` only when there is none (ADR 0002).

Nodes should remain small enough to test and retry independently. Do not
hide an entire lifecycle inside a single opaque node.

### 5.2 Graph edges

-   `load_complaint_context` → `verify_review_request`
-   `verify_review_request` → `await_complaint_decision`
-   `await_complaint_decision` → `load_complaint_decision`
-   `load_complaint_decision` → conditional route:
    -   rejected → `notify_complaint_outcome` → end
    -   changes requested → `request_customer_information` → (customer
        reply event) → `verify_review_request` with a new review version
    -   approved → `create_work_order` → `investigate_complaint`
-   `investigate_complaint` → `recommend_technician`
-   `recommend_technician` → `prepare_assignment_review`
-   `prepare_assignment_review` → `await_assignment_decision`
-   `await_assignment_decision` → `load_assignment_decision`
-   `load_assignment_decision` → conditional route:
    -   approved → `notify_assignment` → `await_work_completion`
    -   rejected / needs revision and attempts < cap (default 3) →
        `recommend_technician` (with persisted feedback)
    -   rejected and cap reached → `escalate_manual_assignment` →
        `await_assignment_decision`
    -   cancelled → cancellation handling → end
-   `await_work_completion` → `validate_completion_details`
-   `await_work_completion` or `await_report_review`, when an admin releases the
    technician → `recommend_technician`. The release event wakes the waiting run
    (ADR 0006)
-   `validate_completion_details` → conditional route:
    -   incomplete → `request_missing_completion_data` → wait for
        technician input → `validate_completion_details`
    -   complete → `generate_completion_report`
-   `generate_completion_report` → conditional route:
    -   report review required → `await_report_review`
    -   no review required → `finalize_work_order`
-   `await_report_review` → review outcome:
    -   changes requested → `request_missing_completion_data` or
        correction step → report generation
    -   accepted → `finalize_work_order`
    -   rejected/cancelled → policy-specific handling
-   `finalize_work_order` → `request_customer_confirmation` → end (run outcome `awaiting_customer_confirmation`; §5.4). Final notifications to the customer and admin come from the `ComplaintCompleted` event, not from a node.

The graph's final routing must use validated decision objects and
current business state, not free-form model text.

### 5.3 Technician eligibility and the empty set

`recommend_technician` calls `find_eligible_technicians` (Doc 02 §2.29)
with the work order's current required skills and its asset's region. It
never reads technician tables directly, and it never adds a technician the
backend did not return.

-   **Candidates found:** rank them, persist the recommendation with
    reasons that cite the returned facts, and go to
    `prepare_assignment_review`.
-   **No candidates:** persist a recommendation with no candidates and the
    reasons (for example, "no technician holds the required skill", or
    "every matching technician is on leave or at the job cap").
    `prepare_assignment_review` then tells the admin that nobody is
    eligible. There are no automatic retries.
-   **The ranking (`rules-1`):** the skill levels of the required skills, then the
    preferred skills, then fewer open jobs, then who is free sooner; name and ID break
    ties. Each place has reasons that name these facts. The review screen ranks the live
    list with the same rules; the saved recommendation is the record.
-   **What the admin can do:** fix the setup data (skills, time off,
    regions), or edit the work order's required skills (Doc 09 §26.9), and
    choose "needs revision". That re-runs `recommend_technician` with the
    current requirements and counts toward the rejection cap (default 3),
    after which `escalate_manual_assignment` applies as before.
-   **No override in the MVP.** The system never assigns an ineligible
    technician, because the assignment-decision use case re-checks
    eligibility at commit time. Policy exceptions are deferred (Doc 12
    §3.4).
-   **Setup gaps appear as reasons, not silent failures.** For example, if
    the asset has no type, the reason says that no skill requirement was
    set.

### 5.4 After the run ends: confirm, reopen, automatic close

The last node, `request_customer_confirmation`, creates the "Is it fixed?" request and ends the run. The graph does not wait for the answer. Nothing after the answer needs a sleeping graph, and a reopen needs a fresh run anyway. The rest is handled by use cases (Doc 02 §2.30):

-   **Fixed:** `ConfirmResolution` completes the complaint. The `ComplaintCompleted` outbox event drives the final notifications (the work the old `notify_final_completion` node did).
-   **No answer:** the scheduled task completes the complaint after `confirmation_days` (Doc 08 §14.3).
-   **Not fixed, or a reopen after completion:** `ReopenComplaint` moves the complaint to `pending_admin_review` and writes `ComplaintReopened`. That event starts a new run (`run_number` plus one, `run_kind = reopen`). The run starts at `load_complaint_context` and `verify_review_request` for a review with `kind = reopen`, then follows the normal path: admin decision, new work order, investigation, recommendation, assignment, work, report, and a new confirmation request. The investigation's context includes the customer's reason and the earlier visit's report.
-   **Reopen rejected:** the review-decision use case returns the complaint to `completed`, `notify_complaint_outcome` tells the customer why, and the run ends.
-   **No old checkpoints:** the earlier run has already ended, so a reopen never resumes an old checkpoint.

### 5.5 The graph as built (Phase 7, Part B)

`app/workflows/lifecycle.py` is version `lifecycle-1` (ADR 0011). It has the nodes
of §5.1 without `notify_*`, `escalate_manual_assignment`, and `handle_failure`:
the use cases post the cards, notifications are Phase 11, the cap and manual
selection are Part C, and a failure marks the run `failed` (§13.2).

-   Each node returns where it goes next (`Command(goto=...)`). Before it routes or
    waits, it reads the business records again (`ReadLifecycleFacts`). The state
    holds only IDs, a counter of assignment rounds, the stage, and the outcome.
-   A complaint that is rejected, cancelled, or completed ends the run wherever it
    is. When a use case refuses because the complaint was cancelled meanwhile, the
    run ends as `cancelled`; any other refusal that no route covers fails the run.
-   The keys: `review:<id>` for the complaint and assignment reviews, `info:<id>`
    for the customer's answer, and `work:<work order>` for every wait after the
    assignment (the technician's work, the missing details, the report review). A
    release, a report, an answer of the technician, an accepted report, and a
    request for changes all wake the run that waits on the work order, and the
    node routes on its status.
-   Admin decisions are `waiting_for_human`; the customer and the technician are
    `waiting_for_external_input`.
-   Keys of the steps: `wf-<run>-work-order`, `wf-<run>-assignment-<round>`,
    `wf-<run>-details-<report>`, `wf-<run>-finalize-<work order>`.
-   `generate_completion_report` only passes on: the report for the customer is saved
    when the admin accepts the technician's report (ADR 0015).

Part C (ADR 0011, decisions 44 to 53) fills in two nodes, still as `lifecycle-1`:

-   `investigate_complaint` reads the context, asks the investigator outside of any
    transaction, and saves the report through `RecordInvestigation`. A work order has
    one investigation: the node finds an existing one and goes on. With
    `INVESTIGATION_MODEL=off` the report is `plain` (facts only); the agent's report is
    `completed`, or `unavailable` with a reason. It never changes the route.
-   `recommend_technician` ranks the eligible technicians (`rules-1`, no model) and saves
    the recommendation through `RecommendTechnicians`; the key is
    `wf-<run>-recommendation-<round>`. A rejection and a release come back here.
-   `prepare_assignment_review` links the recommendation and counts the rejections since
    the work order's last approved review: from the fourth review on, it is a manual
    selection that offers no rejection. There is no `escalate_manual_assignment` node.
-   The run ends itself: `request_customer_confirmation` ends it as `completed`,
    and a cancellation as `cancelled`. The stand-in's "end run" events do nothing
    for it.

## 6. Human-in-the-loop interrupts

Human approval is a durable pause.

### 6.1 Interrupt flow

``` mermaid
sequenceDiagram
    participant G as LangGraph
    participant DB as PostgreSQL
    participant O as Outbox
    participant A as Admin UI
    participant API as Approval API

    G->>DB: Verify review request (created by the originating use case)
    G->>G: Checkpoint and interrupt
    O->>A: Notify admin
    Note over G: No HTTP request or worker remains occupied
    A->>API: Submit decision
    API->>DB: Authenticate, authorize, validate and persist decision
    API->>O: Write resume event / outbox
    O->>G: Trigger workflow resumption
    G->>DB: Reload authoritative decision
    G->>G: Resume from checkpoint
```

The workflow is not resumed directly based solely on the browser's
button click. The approval API first validates and persists the
decision. The graph then resumes using the durable decision record.

### 6.2 Interrupt safety

LangGraph interrupt/resume semantics can cause the interrupted node to
execute again when resumed. Therefore:

-   Avoid non-idempotent side effects before the interrupt.
-   Check the database for an existing decision or answer before calling
    `interrupt()` (§5.1).
-   Give every interrupt a `wake_key` (`review:<id>`, `info:<id>`, or
    `work:<work order>`, §5.5). An event resumes the graph only when its key
    equals the pending one; a cancellation resumes any wait (§13.2).
-   Verify (or idempotently get-or-create) the review request through an idempotent application
    use case.
-   Keep interrupt nodes focused on obtaining a decision.
-   When resumed, load the persisted decision from the database.
-   Validate that the decision applies to the correct complaint/workflow
    and current version.
-   Put only the event ID in the resume payload. Never read the decision
    from it.
-   Use a decision ID and idempotency key.
-   Do not assume in-memory state survived.

An interrupt is a checkpoint boundary, not a database transaction
spanning human time.

### 6.3 Approval decision schema

Illustrative decision:

``` json
{
  "decision_id": "decision-id",
  "review_request_id": "review-id",
  "actor_id": "internal-user-id",
  "decision": "approved",
  "reason": null,
  "selected_technician_id": null,
  "created_at": "timestamp"
}
```

`decision` is one of `approved`, `rejected`, or `changes_requested`. Only the approval use case persists it; the workflow reloads it.

For assignment review, the decision may include the selected technician
and feedback/reason. The backend must validate that the selected
technician remains eligible and available at the time the assignment is
committed.

### 6.4 Requesting information from a person

The workflow never talks to a person, and the chat agent never wakes the
workflow. They meet in the database: the workflow asks for information by
creating an information request (Doc 03 §4.16); the person's chat agent
collects the answer and submits it through a tool; the backend saves it and
wakes the workflow through the outbox.

``` mermaid
sequenceDiagram
    participant WF as Workflow (Celery)
    participant UC as Use case
    participant DB as PostgreSQL
    participant D as Outbox dispatcher
    participant N as Notification worker
    participant App as Person's chat (web app)
    participant AG as Chat agent (API)

    WF->>UC: CreateInformationRequest (idempotent)
    UC->>DB: Request + card message + outbox event (one transaction)
    WF-->>WF: Interrupt, checkpoint, task exits
    D->>N: InformationRequested
    N->>App: Push notification with deep link
    App->>AG: Open the complaint or work-order chat
    AG->>DB: Case context includes the open request
    AG-->>App: Asks conversationally (card shown in the thread)
    App->>AG: Person answers
    AG->>UC: submit_requested_information (tool)
    UC->>DB: Validate, save response, mark answered, outbox event (one transaction)
    D->>WF: Resume task (InformationRequestAnswered)
    WF->>DB: Load the response and re-check
```

Notes:

-   For an admin `request_changes` decision, the decision use case (not a
    node) creates the request, because the admin's comment is the prompt.
-   The node on resume only reads the response and routes; it never writes
    the answer itself.
-   Reminders for unanswered requests are a scheduled task (Doc 08 §14.1).
    There is no automatic expiry or cancellation in the MVP; an admin can
    cancel a request, and the workflow then follows the cancelled outcome.
    The one exception is the `resolution_confirmation`
    request: it expires after `confirmation_days`, and the graph does not
    wait for it (§5.4).

## 7. Durable graph state

LangGraph state should be typed and deliberately limited. Persist
identifiers, workflow progress, validated summaries, and references to
durable business artifacts rather than copying the entire operational
database into graph state.

Illustrative schema:

``` python
from typing import TypedDict, Literal

class ComplaintWorkflowState(TypedDict):
    workflow_id: str
    complaint_id: str
    work_order_id: str | None
    run_number: int            # 1 for the first pass; plus one for each reopen
    run_kind: Literal["initial", "reopen"]
    previous_work_order_ids: list[str]

    current_stage: Literal[
        "complaint_review",
        "awaiting_customer_info",
        "investigation",
        "assignment_review",
        "technician_work",
        "completion_review",
        "finalization",
    ]

    execution_status: Literal[
        "pending",             # run created, not started yet
        "running",
        "waiting_for_human",
        "waiting_for_external_input",
        "completed",
        "failed",
        "cancelled",
    ]

    review_request_id: str | None
    decision_id: str | None

    investigation_artifact_id: str | None
    recommendation_id: str | None
    assignment_id: str | None
    completion_submission_id: str | None
    report_id: str | None

    revision: int
    retry_count: int
    assignment_attempts: int   # capped by policy; escalates to manual assignment
    last_error_code: str | None
    correlation_id: str
```

`work_order_id` is single-valued by design: the MVP allows one open work
order per complaint (Doc 03 §4.8). A reopen starts a new
run with its own work order; earlier work orders are listed in
`previous_work_order_ids` (§5.4).

This is illustrative. State fields should be finalized against actual
graph nodes and database entities. Avoid storing: - Credentials or
authentication tokens. - Full customer profiles. - Unbounded message
history. - Large retrieved-document contents. - Duplicate mutable copies
of complaint/work-order status. - Sensitive data that is not necessary
for resumption.

### 7.1 Authoritative state versus graph checkpoint

  ---------------------------------------------------------------------
  Data                               Authority
  ---------------------------------- ----------------------------------
  Complaint status and fields        PostgreSQL/domain

  Approval decision                  PostgreSQL decision record

  Technician assignment              PostgreSQL assignment record

  Completion evidence                Persisted application
                                     records/object storage

  Workflow progress/checkpoint       LangGraph checkpointer

  Conversation messages              Conversation persistence

  Notification delivery status       Notification/outbox records

  Retrieved document content         Knowledge store, referenced in
                                     artifacts
  ---------------------------------------------------------------------

Graph checkpoint state helps the workflow resume. It does not override a
changed business record.

## 8. Checkpointer and thread identity

Use a persistent LangGraph checkpointer in production. An in-memory
checkpointer is appropriate only for local experiments or tests.

Each complaint lifecycle workflow should use a stable, unique graph
thread identifier. Conceptually:

``` python
config = {
    "configurable": {
        "thread_id": workflow_id,
    }
}
```

A complaint has one workflow per run. `workflow_id` is unique
per run (the complaint plus its run number), so a reopen never reuses an
old checkpoint.

Decision: use the PostgreSQL-backed LangGraph checkpointer in a dedicated schema of the primary database (Doc 03 §8). Spike A confirmed it with these settings (ADR 0002):

-   **Implementation:** the synchronous `PostgresSaver`. The async saver was not tested.
-   **Schema:** the saver uses unqualified table names, so the `langgraph` schema comes from `search_path` on a separate checkpointer connection pool.
-   **Pool:** `autocommit=True`, `prepare_threshold=0`, `row_factory=dict_row`, and `check=ConnectionPool.check_connection`, so broken connections are dropped after an outage.
-   **Creating the tables:** Alembic creates the `langgraph` schema and its grants, and ignores the tables in it. A deploy step, in the same job that runs `alembic upgrade`, then calls `PostgresSaver.setup()` on an autocommit connection. `setup()` runs `CREATE INDEX CONCURRENTLY`, so it cannot run inside a migration transaction. The application never calls it at startup.
-   **Durability:** every run passes `durability="sync"`. The default writes checkpoints in the background, and a killed worker could lose a step that already had side effects.

Pinned versions: langgraph 1.3.2, langgraph-checkpoint 4.4.0 (the spike used 4.3.2; the facts
were checked again in Phase 7, `tests/integration/test_checkpointer_facts.py`), langgraph-checkpoint-postgres 3.3.0, psycopg 3.3.10, psycopg-pool 3.3.4, celery 5.7.0, kombu 5.7.0, redis (Python) 8.2.0.

**Built in Phase 7, Part A (ADR 0011):** the deploy step is the command
`python -m app.commands setup-checkpointer`, run after `alembic upgrade head`; a
second run changes nothing, and repairs an index that broke off (ADR 0016). Migration 0021 creates the `langgraph` schema and takes
all rights on it from `PUBLIC`. The pool belongs to one worker process, has at most
`CHECKPOINT_POOL_SIZE` connections (4), and is made the first time a task needs it.
Only workers and that command import the Postgres saver; the graphs in
`app/workflows` see only LangGraph.

**How long.** The checkpoints of a run go 30 days after its end, and those of a failed run stay (§14). They hold only IDs, so
a deletion on request does not touch them. The records against repeated steps (`idempotency_records` with `wf-…`) stay until
the run has ended, however long it waits: without them, a run that was woken after 31 days failed with `DUPLICATE_RESOURCE`
(ADR 0016, decision 94).

Important requirements: - Stable workflow/thread identity. - Durable
checkpoints. - Access controls for checkpoint storage. - Retention and
cleanup policy. - Monitoring for stale or failed workflows. -
Compatibility strategy for graph state/schema changes. - Avoid treating
checkpoint storage as a substitute for domain records.

## 9. Workflow creation and execution trigger

Complaint creation and workflow initiation must be coordinated reliably.

Recommended sequence:

1.  The customer sends the form, or confirms the card that the agent prepared
    with `create_complaint()` (Doc 09 §8.5).
2.  Both run the same function.
3.  Application validates and creates the complaint, its status history, and its review (approval) request in one database transaction.
4.  The same transaction records an outbox event such as
    `ComplaintCreated`.
5.  Outbox dispatcher publishes/dispatches the event.
6.  Workflow executor starts or advances the graph using the stable
    workflow ID.
7.  Graph loads authoritative complaint context and checkpoints
    progress.

Do not create the complaint in one transaction and depend on an
in-process callback that can disappear before the workflow starts.

Use idempotent workflow-start handling. Repeated `ComplaintCreated`
deliveries must not create multiple lifecycle workflows for the same
complaint. A reopen follows the same pattern: `ComplaintReopened` starts
run N+1, and the start handler is keyed by the complaint and the run
number, so a repeated delivery never starts two runs.

## 10. Side effects, idempotency, and transaction boundaries

LangGraph nodes can be retried, replayed, or resumed. Every node that
performs an external or database side effect must be designed for that
reality.

Examples:

  ---------------------------------------------------------------------
  Operation                          Idempotency strategy
  ---------------------------------- ----------------------------------
  Create review request              Unique request key per complaint
                                     and review stage

  Persist decision                   Unique decision ID; enforce one
                                     valid decision per review/version

  Assign technician                  Assignment operation key and
                                     domain concurrency checks

  Create report draft                Unique draft generation
                                     key/version

  Notify customer/admin              Notification/outbox deduplication
                                     key

  Start workflow                     Unique workflow per
                                     complaint/lifecycle

  Store evidence                     Stable evidence IDs and
                                     upload/session deduplication
  ---------------------------------------------------------------------

Do not hold a database transaction open across LLM calls, retrieval,
notifications, or human approval.

Recommended node pattern: 1. Read current state and relevant records. 2.
Perform external computation (LLM/RAG) outside a database transaction.
3. Validate output. 4. Call application use case to persist the result
in a short transaction. 5. Return identifiers and minimal state updates.
6. Checkpoint.

If an operation times out with an unknown outcome, reconcile by
operation/idempotency ID before retrying.

## 11. Concurrency and stale decisions

Human decisions may arrive late or conflict with another update.

Before applying a decision: - Confirm the review request is still
open. - Confirm the complaint/work-order is in the expected state. -
Confirm the decision actor is authorized. - Confirm the request/version
matches the current revision. - Confirm no prior decision has already
been applied. - For technician assignment, re-check eligibility,
availability, and assignment constraints at commit time. - Use
optimistic concurrency/version checks or appropriate locking in the
application/database layer.

The graph must not assume that because a decision was valid when the UI
opened, it remains valid when submitted.

## 12. Technician work and external input

Technician work can take hours or days. The workflow should wait for
durable events, not keep a graph execution or worker alive.

Possible external events: - Technician accepts/rejects assignment, if
supported. - Technician submits progress or observations. - Technician
uploads evidence. - Technician submits completion details. - Admin
requests changes to report.

Each event should: 1. Authenticate its actor or service source. 2.
Authorize the actor against the work order and action. 3. Validate
payload and business state. 4. Persist the event/data in the database.
5. Write a durable event/outbox record. 6. Trigger workflow
continuation. 7. Reconcile with the graph checkpoint and authoritative
records.

The workflow may use LangGraph interrupts for expected human waits. For
long waits and external events, the executor should resume the persisted
graph only when the event is validated and recorded.

## 13. Celery and graph execution

Celery is the execution mechanism for asynchronous workflow runs;
LangGraph is the workflow orchestration/state engine. They are
complementary.

### Recommended responsibilities

-   API request: authenticate, validate, persist (business change plus outbox row in one transaction), return quickly. The API never executes graph nodes.
-   Outbox dispatcher: reliably enqueue workflow execution.
-   Celery worker: execute/resume a graph run.
-   LangGraph: perform node routing, state transitions, checkpoints,
    interrupts.
-   PostgreSQL: authoritative business state and durable event/outbox.
-   Checkpointer: durable graph state.
-   Redis: Celery broker/cache where configured, not business authority.

### Worker behavior

A worker should: - Load workflow ID and event/run metadata. - Acquire
appropriate execution coordination/lock if needed. - Load persisted
graph checkpoint. - Verify current business state and expected event. -
Run graph until completion, interrupt, or bounded execution limit. -
Persist checkpoint. - Exit.

It should not: - Sleep or poll for human approval while occupying a
worker. - Hold a database transaction across graph execution. - Assume
an event is delivered exactly once. - Start duplicate concurrent graph
executions for one workflow without an explicit concurrency strategy.

**Executor algorithm (one event).** Skip the event if it already has a
receipt. Take the workflow lease. Read the checkpoint. Then do exactly one
of these and record the outcome as the event's receipt:

| Checkpoint | Action | Receipt |
|---|---|---|
| Empty, and this is the start event | `invoke(initial input)` | `started` |
| `next` is set, no interrupt is pending (a run died mid-way) | `invoke(None)`, which continues from the last checkpoint | `recovered` |
| Pending interrupt with the event's `wake_key` | `invoke(Command(resume={"event_id": ...}))` | `resumed` |
| Anything else | Nothing | `ignored_stale`, `ignored_not_started`, or `ignored_cancelled` |

**Execution lock.** A database lease: one `workflow_leases` row per
workflow with an owner, an expiry, a heartbeat, and a fencing token that
goes up by one on each takeover. Start with a 30-second lease and a
heartbeat every 10 seconds, and check that the lease is still held before
recording the result. A session advisory lock also passed the tests, but it
holds a connection for each running workflow and does not work behind a
transaction-mode pooler. The lock does not replace idempotent use cases and
database constraints. Correctness must not depend only on Celery's delivery
semantics.

### 13.1 Early validation

This loop is the riskiest part of the design, so it is proven before the
backend is built (Doc 12 Phase 0.5, Spike A). A throwaway prototype checks:

-   Waiting holds no worker, and the workflow wakes from an outbox event
    through Celery, also after every process restarts.
-   The interrupted node runs again on resume (§6.2). Work before the
    interrupt is idempotent, and the node loads the decision from the
    database, not from the resume payload.
-   One run per workflow under duplicate events and races (§11).
-   The crash and outage cases in §14 and Doc 08 §20.
-   The checkpointer package, version, schema, connection pool, and driver
    (§8), the lock mechanism, and what happens to old checkpoints when the
    graph state changes.

**Result (2026-12-11):** all scenarios passed in three full runs in a row,
with the adjustments now written into §5.1, §6.2, §8, §13, and §14 (ADR
0002, `spikes/spike_a/REPORT.md`). Not yet tested: Linux workers, the
prefork pool, and a connection pooler in front of PostgreSQL.

The spike scenarios become permanent tests in Doc 12 Phase 7 (§17).

**Rebuilt (Phase 7, Part D):** scenarios 1 to 14 run on the lifecycle graph
in `backend/tests/integration/proof/` (marker `proof`), with real dispatcher
and worker processes, Redis, and PostgreSQL. CI runs them on Ubuntu with the
`solo` and the `prefork` pool; the worker-kill scenario comes back through
Redis with both pools, and through the reconciler on every platform (ADR 0011).

**Result (2026-12-20):** all 30 tests passed in a throwaway Linux container
with both pools. The wake time (decision to a run that waits for the next
review, 8 complaints) was p50 0.46 s and p95 0.57 s there, and p50 1.11 s and
p95 1.24 s on Windows. When the tests run in a container, PostgreSQL must not
be that container's PID 1: it adopts the orphaned children of a killed
prefork worker and takes their end for a crashed backend.

### 13.2 The executor as built (Phase 7, Part A)

`app/workflows/executor.py` follows the table above, for any graph that has a
definition: a version, the graph, its first input, its stage, and its final status.
The run's `graph_version` chooses the definition; an unknown version is a
permanent error. Further rules (ADR 0011):

-   The receipt has the consumer `workflow`. Its outcome is one of `started`,
    `resumed`, `recovered`, `ignored_stale`, `ignored_not_started`,
    `ignored_cancelled`, and `ignored_finished`. A duplicate gets no new receipt.
-   A run that is waiting has `execution_status` `waiting_for_human` or
    `waiting_for_external`, and `workflow_runs.waiting_for` holds the `wake_key`
    of its interrupt. The value of an interrupt is only `wake_key` and `waiting`.
-   Every invoke gets `durability="sync"`, a step limit (`WORKFLOW_STEP_LIMIT`,
    50), and the runtime context: the run, the fence, the event ID, and the
    correlation ID. Nodes pass the fence to the use cases.
-   The lease is taken before the checkpoint is read, renewed every third of its
    time by a thread, and released at the end. If it was lost, nothing more is
    written, and the task is tried again.
-   A transient error (Doc 08 §11) leaves the run as it is; the task is tried
    again and the run is `recovered`. A permanent error marks the run `failed`
    with the class of the error as `last_error_code`, never its message.
-   Part D adds recovery (Doc 08 §15). A `recover` event (`WorkflowRecover`)
    sends a stalled run on, whatever its checkpoint shows: it starts a run
    whose checkpoint is empty, continues one with a next step, wakes one that
    waits (its node looks in the database again and waits again when nothing
    is there), and saves where an ended graph stands. Its outcome is
    `recovered`. Progress resets `recover_count`; a failed run gets
    `finished_at`. An ignored stale event for a run whose row still says
    `pending` or `running` saves the checkpoint's progress too: an earlier
    try may have moved the graph on and failed before it said so. A graph
    has ended only when its snapshot has neither `next` nor `tasks`: a step
    whose writes were saved without the checkpoint after them shows no
    `next`, but the graph goes on from those writes.
-   Part B adds the kind `cancel` (`ComplaintCancelled`): it resumes whatever the
    run waits for, and the node that wakes ends the run (§15).

## 14. Failure handling and recovery

  ---------------------------------------------------------------------
  Failure                            Recovery
  ---------------------------------- ----------------------------------
  LLM provider error                 Retry within configured limits;
                                     checkpoint before/after safe
                                     boundaries

  Retrieval service error            Retry or route to safe fallback;
                                     do not fabricate technical
                                     evidence

  Node exception                     Record error metadata; retry if
                                     classified transient

  Worker killed                      Re-delivery/recovery loads last
                                     durable checkpoint

  Duplicate event                    Deduplicate by event/workflow
                                     operation key

  Human decision already applied     Reconcile decision record; avoid
                                     reapplying mutation

  Stale approval                     Reject or route to review; do not
                                     apply against changed state

  Notification failure               Retry notification outbox
                                     separately

  Checkpoint storage unavailable     Fail safely; do not claim workflow
                                     progress is durable

  Graph state version mismatch       Apply controlled migration or
                                     route to recovery; do not
                                     deserialize blindly

  Business record changed externally Reload authoritative record and
                                     re-evaluate expected transition
  ---------------------------------------------------------------------

**Graph versions.** If the node a thread is waiting in is renamed or
removed, resuming raises no error: the thread ends and looks completed.
Therefore:

-   `workflow_runs.graph_version` stores the version each run started with.
-   Never rename or remove a node that a thread can wait in.
-   New state fields are optional, and nodes read them with `.get()`.
-   For a breaking change, keep the old graph version until its threads
    finish, or migrate them explicitly.

**On a server (Phase 12, Part I, ADR 0016).** The old app cannot go on with runs of a newer graph. So a release has no way back
when `LIFECYCLE_VERSION` or the library of the checkpoints has another version, and the script says so before.

A failed workflow must have an operational recovery path. It should not
silently remain stuck or automatically make a potentially unsafe
business decision.

**As built (Phase 7, Part D).** A run that should move by itself (`pending`
or `running`) but has no live lease and has not changed for
`WORKFLOW_STALL_SECONDS` (300) is stalled. The reconciler sends it on up to
`WORKFLOW_RECOVER_LIMIT` (3) times; then the sweep marks it `failed`
(`STALLED`) and saves a task failure, and an operator decides (§15). Neither
reads or edits a checkpoint: the executor does that when the `recover` event
arrives (§13.2). Checkpoints of runs that were completed or cancelled 30
days ago are deleted every hour (`checkpoints_deleted_at`); the business
records stay, and failed runs keep theirs.

**Events that got lost (Phase 12, Part F, ADR 0016).** A run that waits for a person is not
stalled, so the reconciler never looks at it. When the message about the decision was lost with
Redis, the run waited for ever, and no alert spoke. Now every event of the workflow leaves a
receipt, also when no run waits for it. An event that was sent 30 minutes ago and has none is sent
again, by the job `resend_lost_events` every 10 minutes.

**After a restore** the checkpoints fit the business data, because one `pg_dump` saves both at the
same moment. A run that waited goes on with the next decision. One that was at work is
stalled, and the reconciler sends it on. What was with a worker is sent again at once (Doc 11 §15).

## 15. Cancellation and manual recovery

The system should support authorized cancellation where business policy
permits.

Cancellation should: - Be recorded as a domain event/decision. -
Validate the current complaint/work-order state. - Prevent inappropriate
future transitions. - Reconcile pending tasks, notifications, and
assignments. - Mark or terminate the workflow using a controlled path. -
Preserve audit history.

Manual recovery may include: - Retry a safe failed node. - Resume from a
checkpoint after correcting a transient infrastructure issue. -
Reconcile graph state with business records. - Move a workflow into an
explicit recovery state. - Require admin intervention for ambiguous or
conflicting state.

**Cancellation.** `CancelComplaint` (Doc 02 §2.30) changes
the business state and writes `ComplaintCancelled`. The workflow does not
decide it. The handler marks the run `cancelled`, and the graph is never
resumed: resume tasks check the complaint status first and skip a
cancelled or finished complaint. A node that is running at that moment
fails its next use-case call on the state guard; it catches that, ends the
run as `cancelled`, and raises no failure alert. The use case cancels
pending approval requests and open information requests in the same
transaction, so no stale card stays actionable. This works at every
interrupt without a special route in the graph, and the "cancelled"
routes in §5.2 use the same mechanism.

Do not edit checkpoint data casually in production. Recovery operations
should be audited and ideally implemented as supported administrative
commands.

**The commands (Phase 7, Part D; ADR 0011).** Operators with access to the
server use `python -m app.commands workflows`:

-   `status`: runs by status, the oldest waits, stalled runs, open task
    failures, and checkpoints due for deletion.
-   `stalled`: stalled and failed runs, and open task failures, with IDs,
    statuses, and codes only.
-   `recover <run> --reason`: sends a stalled or failed run on, or a waiting
    run whose event was lost. Refused for an ended run, a run of the
    stand-in, a run whose checkpoints were deleted, and a run whose lease is
    held. It resolves the open failures of the run.
-   `retry-event <event> --reason`: the dispatcher sends an event again that
    it gave up on, or whose task gave up. Refused when the event has a receipt.
-   `dismiss-failure <failure> --reason`: nobody will retry it.

Each change and its audit event (source `command`, with the reason) are one
transaction. None of them edits a checkpoint.

## 16. Observability

Every workflow execution should carry: - `workflow_id` -
`complaint_id` - `work_order_id` if present - `correlation_id` -
`event_id` - `execution_id` - graph/node name - checkpoint/revision
identifier - actor/system execution context - retry count - start/end
timestamps - result/error classification

Monitor: - Workflows by business and execution status. - Age of human
approval waits. - Stuck workflow age. - Node duration and failure
rate. - Retry and duplicate event rate. - Checkpoint failures. - Outbox
backlog. - Notification delivery failures. - Graph/business-state
divergence. - Workflows that exceed expected stage duration.

Do not log tokens, unnecessary personal information, or unrestricted
prompt contents. Workflow traces in the LLM tracing vendor follow Doc 11
§16.6: node inputs and outputs are masked, and workflow state should hold
IDs and short summaries rather than raw complaint text where possible.

**As built (Phase 12, Part E, ADR 0016).** Each line of a workflow task has the request, event,
task, workflow, complaint and organization. `python -m app.commands state` shows runs that
stall (a warning after 10 minutes) and runs that were given up (critical, until somebody
recovers or dismisses them). A run that waits for a person is no problem, however long. The
checkpointer names the one type of ours that it may read (`Waiting`): LangGraph warned about it
at each read, and says that a later version will refuse it.

## 17. Testing strategy

### Unit tests

-   Node transformations.
-   Conditional routing.
-   Decision parsing/validation.
-   Structured state updates.
-   Retry classification.

### Application integration tests

-   Review request creation.
-   Approval/rejection use cases.
-   Assignment validation and persistence.
-   Completion submission and report persistence.
-   Idempotency behavior.
-   Authorization and concurrency checks.

### Graph tests

-   Complaint approval path.
-   Complaint rejection path.
-   Assignment approval.
-   Assignment revision/rejection loop.
-   Missing technician completion details.
-   Report review and correction loop.
-   Interrupt and resume.
-   Checkpoint restoration after simulated process loss.
-   Duplicate events.
-   Stale/conflicting decisions.
-   Cancellation.
-   Failure recovery.

### End-to-end tests

Run a complaint through the workflow using a test database, fake
model/provider, and controlled external events. Assert both graph
outcomes and authoritative database state. Do not rely solely on
model-generated text for assertions.

## 18. Proposed module organization

Illustrative organization:

``` text
app/
  workflows/
    complaint/
      graph.py
      state.py
      config.py
      nodes/
        review.py
        investigation.py
        recommendation.py
        assignment.py
        technician_work.py
        completion.py
        notifications.py
      routing.py
      interrupts.py
      executor.py
      recovery.py
      tests/
  infrastructure/
    checkpointing/
      factory.py
    execution/
      locks.py
      dispatch.py
```

Nodes should call application services/use cases. Do not embed SQL or
duplicate domain transition rules in graph nodes.

## 19. Architectural decisions

  ---------------------------------------------------------------------
  Decision                           Rationale
  ---------------------------------- ----------------------------------
  Complaint-centric durable workflow Each service case has an
                                     independently traceable lifecycle

  Chat agent and lifecycle graph are Conversation stays responsive;
  separate concerns                  workflow survives long waits

  LangGraph for explicit             Durable progress, routing, and
  orchestration/checkpointing        interrupt/resume

  PostgreSQL remains business-state  Prevent divergence between graph
  authority                          and domain records

  Persistent checkpointer in         Survive process restarts and long
  production                         waits

  Human approvals use interrupts     Pause safely without holding
                                     requests/workers

  Human decisions persist before     The graph resumes from a confirmed
  graph resumes                      decision

  Application use cases own          Centralize authorization,
  mutations                          validation, transactions, and
                                     domain invariants

  Celery runs bounded graph          Scale async execution without
  executions                         treating workers as workflow state

  Outbox starts/resumes workflows    Avoid lost dispatch between
  reliably                           database commit and enqueue

  Idempotent nodes and event         Safe retries and duplicate
  handling                           deliveries

  Stable workflow ID/thread ID       Reliable checkpoint lookup and
                                     correlation

  State stores references and        Avoid bloated, stale, or sensitive
  bounded context                    checkpoint data

  Concurrency checks before          Prevent stale approvals and
  consequential transitions          duplicate assignments
  ---------------------------------------------------------------------

## 20. Decisions intentionally left open

-   Subgraphs inside the single complaint graph (investigation/completion) remain an internal option; the lifecycle stays one graph per complaint.
-   Detailed transition guards (status enums are resolved: Doc 03 §4.6).
-   Whether technician acceptance is a separate approval stage.
-   Whether report review is always required or conditionally required.
-   Final lease and task timeout values (starting values: §13).
-   Workflow retry limits and retry schedules.
-   Recovery/admin tooling.
-   Exact Celery task boundaries and event payloads, finalized in
    Document 08.
-   Approval and workflow event/API schemas, finalized in Document 09.

## 21. Summary

LangGraph is the durable orchestration layer for the FieldOps complaint
lifecycle. The chat agent remains responsible for conversational
reasoning and tool selection; the graph coordinates the lifecycle;
application/domain services validate and persist business operations;
PostgreSQL remains authoritative.

Human approvals and technician input are persisted external events. The
graph checkpoints and pauses, then resumes only after the relevant
decision or submission is authenticated, authorized, validated, and
recorded. Celery executes bounded graph runs and exits, rather than
holding workers while the workflow waits.

This design supports long-running real-world service processes while
keeping retries, interruptions, human decisions, and business
consistency explicit and testable.
