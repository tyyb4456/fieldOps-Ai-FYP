# 02. Backend Architecture and Request Lifecycle

**Project:** FieldOps AI\
**Status:** Draft

This document defines the backend's internal structure, layer
responsibilities, request lifecycle, module communication, and execution
of synchronous, asynchronous, and AI-driven operations.

## 2.1 Backend architectural goals

The backend must: 1. Separate HTTP handling from business logic. 2.
Separate business rules from infrastructure implementations. 3. Isolate
AI logic from operational business logic. 4. Support synchronous and
asynchronous operations. 5. Support durable, long-running workflows. 6.
Provide clear interfaces between modules. 7. Enforce authentication and
authorization consistently. 8. Maintain database consistency through
transactions. 9. Support testing without requiring every external
service. 10. Allow components to evolve without unnecessary coupling.

## 2.2 Chosen backend architecture

We will use a **layered architecture combined with modular domain
boundaries**.

The five primary logical layers are:

1.  **API / Presentation Layer:** HTTP, validation, authentication,
    response handling.
2.  **Application Layer:** Use cases, coordination, transaction
    boundaries.
3.  **Domain Layer:** Business rules, entities, state transitions,
    validation.
4.  **Infrastructure Layer:** Database, Redis, LLMs, storage, external
    integrations.
5.  **Execution / Runtime:** FastAPI processes, Celery workers, workflow
    execution.

These are logical layers, not necessarily five independently deployed
applications.

## 2.3 Layer 1: API / Presentation Layer

**Technology:** FastAPI

Responsibilities: - HTTP routes - Request parsing - Input schema
validation - Authentication - Authorization checks or dependencies -
Request context - Calling application use cases - HTTP response
formatting - Error translation - Streaming responses - Upload endpoints

### Example

Primary customer complaint intake is through the chat interface, not a
complaint-submission REST endpoint:

``` text
Customer Chat UI
  -> Chat API
  -> Conversation Use Case
  -> Customer Agent
  -> create_complaint() tool: prepares a card, and creates nothing
  -> The customer confirms with the button of the card (Doc 09 §8.5)
  -> The same function as behind the form (`report_problem`)
```

That function derives trusted actor/account context, validates input and asset
scope, applies business rules, and persists the complaint and outbox event. The
form (`POST /api/v1/complaints`, Doc 09 §10.4) uses the same one. It always
stays, and it is the main way until the evaluation of Phase 6 (ADR 0010).

The API layer should remain thin. Avoid giant endpoints containing
customer validation, asset queries, priority decisions, LLM calls,
database writes, workflow initiation, messaging, and retry logic.

## 2.4 Layer 2: Application Layer

The application layer implements **use cases**---operations the system
performs to achieve business objectives.

Examples: - `CreateComplaint` - `SubmitComplaintForApproval` -
`ApproveComplaint` - `RejectComplaint` - `InvestigateComplaint` -
`RecommendTechnician` - `ApproveTechnicianAssignment` -
`AssignTechnician` - `SubmitWorkCompletion` - `GenerateCompletionReport`

Responsibilities: - Coordinate domain modules - Retrieve required data -
Apply operation-level rules - Call domain services - Invoke AI when
required - Start or resume workflows - Coordinate database
transactions - Schedule background tasks - Return application results

### Example: CreateComplaintUseCase

``` mermaid
flowchart TD
    A[CreateComplaint Use Case] --> B[Validate Customer]
    B --> C[Validate Asset Access]
    C --> D[Create Complaint + Status History + Review Request]
    D --> E[Write ComplaintCreated Outbox Event]
    E --> F[Commit Transaction]
    F --> G[Return Confirmed Result]
```

The workflow starts asynchronously: the outbox dispatcher publishes the
`ComplaintCreated` event and a Celery worker starts the lifecycle graph
(Doc 06 §9).

The use case coordinates. It does not need to know how PostgreSQL
executes a query, how an LLM provider makes HTTP requests, or how a
notification provider delivers messages.

### Why use cases?

Without a use-case layer, business operations become distributed across
API endpoints, agent tools, Celery tasks, workflow nodes, and database
callbacks. Eventually multiple places implement slightly different
versions of the same operation.

A use case provides one controlled entry point. An admin approval
endpoint and an AI-triggered workflow can reuse the same underlying
operation instead of duplicating logic.

## 2.5 Layer 3: Domain Layer

The domain layer contains FieldOps AI's core business rules independent
of FastAPI, Celery, LangChain, Redis, or a particular database
implementation.

Responsibilities: - Business entities - Domain rules - State
transitions - Validation of business invariants - Domain services -
Business-specific exceptions - Value objects

### Complaint lifecycle example

``` text
pending_admin_review
  ↓
approved                      (work order created by the workflow)
  ↓
investigation_in_progress     (investigation + technician recommendation)
  ↓
pending_assignment_approval
  ↓
assigned
  ↓
in_progress
  ↓
pending_report_review         (after completion details are validated)
  ↓
awaiting_customer_confirmation  (report accepted; customer asked "Is it fixed?")
  ↓
completed
```

There is no draft state: a complaint exists only after its creation
transaction commits (Doc 03 §2.1). Canonical enums live in Doc 03 §4.6.

Alternative outcomes include:

- `pending_admin_review → rejected` (terminal)
- `pending_admin_review → awaiting_customer_info → pending_admin_review`
  (request changes; reopened as a new review version)
- `pending_assignment_approval → investigation_in_progress` (assignment
  rejected; recommendation re-run, capped by policy)
- `in_progress → awaiting_completion_details → pending_report_review`
  (completion details incomplete, then complete)
- `assigned`, `in_progress`, or `awaiting_completion_details` →
  `investigation_in_progress` (an admin releases the technician; also from
  `pending_report_review` when the report says `not_fixed`)
- `pending_report_review → in_progress` (report changes requested)
- `awaiting_customer_confirmation → completed` (customer says fixed, or no
  reply within the confirmation period)
- `awaiting_customer_confirmation → pending_admin_review` (customer says
  not fixed; reopen review)
- `completed → pending_admin_review` (customer reopens within the window)
- `pending_admin_review → completed` (a reopen review is rejected; the
  earlier outcome stands)
- `→ cancelled` from the statuses listed in Doc 03 §4.18, by a customer or
  an admin

The domain defines allowed transitions. The complete list is the transition
policy in Doc 03 §4.6.

``` python
def approve_complaint(complaint):
    if complaint.status != ComplaintStatus.PENDING_ADMIN_REVIEW:
        raise InvalidComplaintTransition()

    complaint.status = ComplaintStatus.APPROVED
```

**Domain vs application:** - Domain: Is this business operation or state
transition valid? - Application: What steps must be coordinated to
perform it?

For example, the domain says a complaint cannot be approved after
rejection. The application loads the complaint, checks the approver,
performs the transition, and saves it together with an outbox event (which resumes the workflow and notifies the customer asynchronously).

## 2.6 Layer 4: Infrastructure Layer

Infrastructure implements technical mechanisms used by application and
domain layers.

  Infrastructure           Implementation
  ------------------------ -------------------------------------
  Operational database     PostgreSQL
  ORM/data access          SQLAlchemy
  Vector search            pgvector
  Cache/task broker        Redis
  Background execution     Celery
  LLM provider             Model provider SDK
  File storage             S3-compatible storage or equivalent
  Notifications            Email/push provider
  Workflow checkpointing   PostgreSQL-backed LangGraph checkpointer
  Embeddings               Embedding provider

Application and domain logic should not be tightly coupled to
provider-specific implementations.

For example, application logic requests
`notification_service.send_message(...)` rather than knowing whether the
message is delivered by WhatsApp, email, or another provider.

## 2.7 Layer 5: Execution and runtime

The backend uses different execution environments.

### FastAPI API server

Handles incoming HTTP requests, authentication, user-facing operations,
lightweight coordination, streaming chat, approval actions, and
enqueueing background tasks.

### Celery workers

Handle long AI investigations, RAG ingestion, document processing,
embedding generation, completion report generation, background
notifications, and scheduled tasks.

### Workflow execution

LangGraph lifecycle graphs execute only inside Celery workers, never in
the API process. Conversational agents (LangChain) run in the API process
so responses can stream, and they change business state only through
application use cases. Persistent workflow state allows execution to stop and
resume independently of the process that originally started it.

The API should not remain alive for the entire complaint lifecycle.

## 2.8 Dependency direction

Dependencies should flow inward toward business logic, not outward
toward infrastructure.

``` mermaid
flowchart TD
    A[API / External Entry Points<br/>FastAPI · Agent tools · Celery handlers] --> B[Application Layer<br/>Use cases · Coordinators]
    B --> C[Domain Layer<br/>Business rules · Entities · State transitions]
    I[Infrastructure implementations] -. implements interfaces used by .-> B
    I -. provides persistence/services to .-> C
```

The domain should not import FastAPI, LangChain, or Celery. These are
implementation technologies, not business concepts.

A complaint entity should not care whether a request arrived through
FastAPI or whether an investigation ran in Celery.

## 2.9 Backend module organization

Preliminary structure:

``` text
backend/
├── app/
│   ├── main.py
│   ├── config.py
│   ├── api/
│   │   ├── router.py
│   │   ├── auth.py            # connects Clerk and the sign-in use cases (ADR 0005)
│   │   ├── dependencies/
│   │   ├── middleware/
│   │   └── v1/                # route groups mirror Doc 09 §23
│   │       ├── conversations/
│   │       ├── complaints/
│   │       ├── reviews/
│   │       ├── assignments/
│   │       ├── work_orders/
│   │       ├── technician/
│   │       ├── admin/
│   │       ├── knowledge/
│   │       ├── uploads/
│   │       └── me/
│   ├── application/
│   │   ├── complaints/
│   │   ├── approvals/
│   │   ├── assignments/
│   │   ├── work_orders/
│   │   ├── conversations/
│   │   ├── information_requests/
│   │   ├── setup/             # catalogs, technicians, customers, assets (§2.29)
│   │   ├── imports/           # CSV import validate/commit (Doc 08 §13.1)
│   │   ├── identity/          # sign-in: from a verified token to the actor (Doc 04 §3)
│   │   ├── organizations/     # create an organization, staff members and roles (Doc 04 §12)
│   │   ├── invitations/       # invite, resend, revoke, claim (Doc 04 §5)
│   │   ├── queries/           # read/query services used by routers and tools
│   │   └── reports/
│   ├── domain/
│   │   ├── complaints/
│   │   │   ├── entities.py
│   │   │   ├── enums.py
│   │   │   ├── rules.py
│   │   │   ├── exceptions.py
│   │   │   └── services.py
│   │   ├── technicians/
│   │   ├── work_orders/
│   │   ├── approvals/
│   │   ├── assets/
│   │   ├── conversations/
│   │   ├── information_requests/
│   │   ├── organizations/
│   │   └── service_history/
│   ├── ai/
│   │   ├── agents/
│   │   ├── tools/
│   │   ├── prompts/
│   │   ├── schemas/
│   │   └── services/
│   ├── workflows/
│   │   └── complaint/         # single lifecycle graph (Doc 06)
│   ├── knowledge/             # documents, ingestion, retrieval (Doc 07)
│   ├── infrastructure/
│   │   ├── database/
│   │   ├── repositories/
│   │   ├── outbox/
│   │   ├── checkpointing/
│   │   ├── llm/
│   │   ├── observability/     # tracing client factory and trace masking (Doc 11 §16.6)
│   │   ├── knowledge/         # PDF processes, splitter, embedders, scanners (Doc 07)
│   │   ├── storage/
│   │   ├── notifications/
│   │   └── external_services/
│   ├── commands/              # operator commands run on the server (Doc 04 §12)
│   ├── workers/               # Celery: thin tasks and their schedule (Doc 08 §21)
│   │   ├── celery_app.py
│   │   ├── jobs.py            # what the tasks do, also without Celery
│   │   └── publisher.py       # gives outbox events to Celery
│   └── common/
│       ├── exceptions/
│       ├── types/
│       └── utilities/
├── migrations/
├── tests/
└── pyproject.toml
```

This is the canonical backend layout; Documents 01, 05, 08, 09, and 12 defer to it. The dependency structure
matters more than whether a folder is named `services` or `use_cases`.

## 2.10 Module boundaries and communication

A module owns its data and rules, and exposes defined operations.

Example interface:

``` python
class TechnicianService:

    async def find_eligible_technicians(
        self,
        requirements,
    ):
        ...
```

Complaint Investigation does not need to know how availability is
calculated or certification data stored. It requests eligible
candidates.

Another example:

``` python
class ComplaintService:

    async def get_complaint(self, complaint_id):
        ...

    async def transition_status(
        self,
        complaint_id,
        new_status,
    ):
        ...
```

The Assignment module should not independently update complaint status
with direct SQL.

**Prefer:** Module A calls Module B's public interface, and Module B
enforces its own rules.

**Avoid:** Module A directly edits Module B's tables, bypassing
validation.

Direct database access can be appropriate for read queries or carefully
designed internal repositories, but cross-module writes must respect
ownership and invariants.

## 2.11 Repository pattern and database access

Repositories or data-access services isolate database operations from
business/application logic.

Example:

``` python
class ComplaintRepository:

    async def get_by_id(self, complaint_id):
        ...

    async def create(self, complaint):
        ...

    async def save(self, complaint):
        ...
```

Application logic uses the repository; its implementation may use
SQLAlchemy and PostgreSQL.

``` text
Application Use Case
        ↓
ComplaintRepository Interface
        ↓
SQLAlchemy Implementation
        ↓
PostgreSQL
```

Benefits: separation of business logic and SQL, consistent data access,
easier unit testing, transaction management, and query control.

**Decision (ADR 0003):** sessions, repositories, and use cases are
synchronous, so the API, Celery tasks, and graph nodes share one code path.
Routes that use the database are plain `def` functions. Async routes such as
chat streaming call use cases through the thread pool. The `async def`
examples in this document are illustrative.

We will not create a repository for every table automatically. Use
abstractions when they clarify data access, ownership, or testing. Avoid
pattern-heavy code without practical value.

## 2.12 Request lifecycle: standard API request

### Scenario: admin approves a complaint

``` mermaid
sequenceDiagram
    participant Admin
    participant UI as Frontend
    participant API as FastAPI
    participant Auth as Auth
    participant UC as Application Use Case
    participant Domain as Complaint Domain
    participant DB as PostgreSQL
    participant WF as Workflow
    participant Task as Celery

    Admin->>UI: Click Approve
    UI->>API: POST /api/v1/reviews/{review_id}/decision
    API->>Auth: Authenticate and authorize
    Auth-->>API: Admin identity
    API->>UC: ApproveComplaint
    UC->>DB: Load complaint
    DB-->>UC: Complaint record
    UC->>Domain: Validate transition
    Domain-->>UC: Valid
    UC->>DB: Persist approval, status, audit, outbox event (one transaction)
    DB-->>UC: Committed
    UC-->>API: Approval result
    API-->>UI: 200 OK
    UI-->>Admin: Approval recorded
    DB->>Task: Outbox dispatcher enqueues resume task
    Task->>WF: Resume complaint workflow
```

Steps: 1. Frontend sends approval request. 2. FastAPI validates,
authenticates, checks resource access, and invokes the use case. 3. Use
case retrieves the complaint, checks current status and approval
context, calls domain transition, records approval, and saves. 4. Domain
validates transition rules. 5. Database commits the approval, status change, audit record, and outbox event atomically. 6. Frontend receives confirmation. 7. The outbox dispatcher enqueues a resume task and the workflow resumes asynchronously (creates the work order, then starts technical investigation).

## 2.13 Request lifecycle: AI conversation

Customer says: "My inverter has stopped working, and the entire system
is producing no electricity."

``` mermaid
flowchart TD
    A[Customer sends message] --> B[API authenticates]
    B --> C[Load conversation context]
    C --> D[Chat Application Use Case]
    D --> E[AI Agent]
    E --> F{Needs a tool?}
    F -->|No| G[Generate response]
    F -->|Yes| H[Invoke controlled tool]
    H --> I[Application Use Case]
    I --> J[Validate business rules]
    J --> K[Execute operation]
    K --> L[Return tool result]
    L --> E
    E --> G
    G --> M[Persist conversation]
    M --> N[Return response]
```

The agent does not directly execute complaint creation logic.

``` text
LLM
 ↓
Tool call: create_complaint
 ↓
Tool handler
 ↓
PrepareReport: a card in the chat
 ↓
The customer presses the button
 ↓
ConfirmPreparedAction -> report_problem
 ↓
Validation
 ↓
Database
```

The tool handler adapts the AI to the application layer. The same use
case can be invoked from REST, an AI agent, an internal workflow, an
admin interface, or a future integration. Complaint rules should have
one authoritative implementation.

### Complaint intake path

The primary customer complaint-creation path is not a direct complaint-submission REST endpoint. It is:

``` text
Customer Chat UI
  -> Chat API
  -> Conversation Use Case / Context Assembly
  -> Customer Agent (create_agent)
  -> create_complaint() tool
  -> A card in the chat (`prepared_actions`), and nothing is created
  -> The customer confirms with its button
  -> Domain validation + authorization + idempotency
  -> PostgreSQL transaction: complaint, link to the chat, card, Outbox event
  -> The card shows the reference and the status, and the agent learns it in its next answer
```

The form (`POST /api/v1/complaints`, Doc 09 §10.4) runs the same function. Both use the `Idempotency-Key` of the client, and a card creates at most one complaint, whatever the key is.

### Role-scoped conversations

The same chat API and conversation infrastructure supports role-scoped conversations for customers, admins, and technicians. The resolver uses the authenticated actor, the conversation metadata, the linked complaint or work order, and the authorized purpose to select the agent configuration and the context.

-   **Admin conversational review.** When the lifecycle reaches admin review, the LangGraph workflow persists its waiting state and interrupts. The admin can discuss the complaint through an Admin Agent conversation, which receives authorized complaint details, review context, investigation results when available, and appropriate tools. An approval or rejection tool or API action calls the application use case. The backend authenticates and authorizes the admin, validates the lifecycle state and the decision, persists the decision, and records an outbox event. The workflow resumes asynchronously from the persisted decision. The conversation never owns or directly manipulates graph state.
-   **Technician conversational work.** After assignment, the technician can use a Technician Agent conversation linked to the work order and complaint. Context is scoped to the technician's authorized assignment: the complaint summary, the work order, the approved investigation, relevant equipment history, applicable knowledge, and prior work evidence. The agent assists with troubleshooting and with recording actual observations, measurements, actions, parts, and evidence through validated tools. Persisted technician updates and events can trigger workflow continuation or validation. A technician chat turn alone never advances the lifecycle state.

### General Admin and Technician conversations

Conversation creation supports conversations without complaint or work-order context. The API accepts a purpose and scope and optional entity links. The backend validates the requested type against the authenticated actor and derives the agent role from server-side identity and authorization. The request lifecycle for a general conversation is:

1.  Authenticate the request with Clerk and resolve the internal actor.
2.  Authorize the actor to use the selected conversation scope.
3.  Load the conversation and its permitted history, or create a new general conversation.
4.  Build context from the role, the organization scope, optional linked entities, and the request intent.
5.  Select the role-specific agent configuration and its allowlisted tools.
6.  Run the agent. Read and query tools call authorized application query services. Mutation tools call application use cases.
7.  Stream response and tool lifecycle events to the client.
8.  Persist messages and tool execution metadata according to the conversation persistence policy.
9.  For successful mutations, report only the confirmed application result. If the use case emits an outbox event, asynchronous lifecycle processing stays independent.

General operational queries (pending approvals, overdue complaints, a technician's schedule) are read operations and never start a complaint lifecycle graph. A graph is started or resumed only by a relevant persisted domain event or an explicitly defined workflow operation.

The backend exposes reusable query services such as `ListPendingApprovals`, `ListComplaints`, `GetComplaintStatistics`, `ListUnassignedComplaints`, `ListOverdueWorkOrders`, `GetTechnicianSchedule`, and `ListMyWorkOrders`. Tool adapters and HTTP routers call the same application services, never one another.

General conversation context is not a bulk data dump. Query tools apply scope, filtering, pagination, and DTO minimization. For large results they return concise structured summaries and paginated records, and the agent may ask for filters instead of retrieving everything.

## 2.14 Request lifecycle: long-running investigation

Technical investigation can take significant time (manuals, history,
retrieval, model reasoning), so it never runs inside an HTTP request. It
is a node of the single lifecycle graph (Doc 06), executed in a Celery
worker after the admin approval is committed.

``` mermaid
sequenceDiagram
    participant UC as ApproveComplaint Use Case
    participant DB as PostgreSQL
    participant D as Outbox Dispatcher
    participant Q as Redis
    participant W as Celery Worker
    participant WF as LangGraph
    participant AI as AI / RAG

    UC->>DB: Persist decision + outbox event (one transaction)
    D->>DB: Claim outbox event
    D->>Q: Publish resume task
    Q->>W: Deliver task
    W->>WF: Resume graph (create work order, investigate)
    WF->>AI: Investigate
    AI->>DB: Retrieve knowledge and context
    AI-->>WF: Findings
    WF->>DB: Save investigation report via use case
    WF->>DB: Update workflow status
```

User-requested long operations (report generation, document ingestion)
return an `operation_id` and are polled at
`GET /api/v1/operations/{operation_id}` (Doc 09 §14.2):

``` json
{ "operation_id": "op_123", "status": "processing" }
```

## 2.15 Request lifecycle: human approval

A workflow may require the admin to approve an AI technician
recommendation.

``` mermaid
flowchart TD
    A[Backend filters eligible technicians] --> B[AI ranks eligible candidates]
    B --> B2[Backend re-validates eligibility]
    B2 --> C[Persist recommendation and assignment proposal]
    C --> D[Persist pending approval]
    D --> E[Notify admin]
    E --> F[Workflow checkpoint]
    F --> G[Workflow execution ends]
    G --> H[Admin reviews proposal]
    H --> I{Decision}
    I -->|Approve| J[Record approval]
    I -->|Reject| K[Record rejection]
    J --> L[Resume workflow]
    K --> M[Resume alternative path]
```

**Do not keep a worker waiting for the admin.**

Bad:

``` python
while not admin_responded:
    await asyncio.sleep(30)
```

Correct:

``` text
Create pending approval
       ↓
Persist checkpoint
       ↓
Stop execution
       ↓
Wait for external event
       ↓
Admin decision arrives
       ↓
Resume workflow
```

Approval is an application operation. Workflow resumption is a separate
execution concern. Detailed graph state, interrupts, checkpoints, and
resumption belong in Document 06.

## 2.16 Dependency injection

FastAPI dependency injection supplies database sessions, authenticated
users, use cases, repositories, services, and configuration.

Example:

``` python
@router.get("/complaints/{complaint_id}")
async def get_complaint(
    complaint_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    use_case: GetComplaintUseCase = Depends(get_get_complaint_use_case),
):
    return await use_case.execute(
        complaint_id=complaint_id,
        user=current_user,
    )
```

Avoid constructing all dependencies inside use cases:

``` python
# Avoid tightly coupled construction
class CreateComplaintUseCase:

    def __init__(self):
        self.db = Database()
        self.llm = OpenAI()
        self.notifications = WhatsAppClient()
```

Prefer constructor injection:

``` python
class CreateComplaintUseCase:

    def __init__(
        self,
        complaint_repository,
        asset_service,
        outbox_writer,
    ):
        self.complaint_repository = complaint_repository
        self.asset_service = asset_service
        self.outbox_writer = outbox_writer
```

Dependencies are supplied externally. The use case doesn't need to know
how they were constructed.

We will use FastAPI dependencies and straightforward constructors
initially, not an elaborate custom DI container.

## 2.17 Transaction boundaries

Operations modifying multiple related records require appropriate
database transactions.

### Complaint approval

``` text
BEGIN TRANSACTION

    Insert approval record

    Update complaint status

    Insert audit record

    Insert outbox event

COMMIT
```

If a failure occurs before commit, roll back. We should not have an
approval record without the corresponding status change, or an approved
complaint without approval history.

### Avoid transactions around AI calls

Bad:

``` text
BEGIN TRANSACTION
    Load complaint
    Call LLM for 60 seconds
    Wait for external API
    Update records
COMMIT
```

This holds database resources and increases lock/timeout risks.

Better:

``` text
Read required data
      ↓
Perform AI operation outside transaction
      ↓
Validate proposal
      ↓
Open short transaction
      ↓
Persist changes
      ↓
Commit
```

AI execution and external network calls generally happen outside
database transactions.

## 2.18 Reliable background-task scheduling

Potential failure:

``` text
Complaint approved in PostgreSQL
        ↓
Attempt to enqueue Celery task
        ↓
Redis unavailable
        ↓
Task never scheduled
```

The complaint is approved, but investigation never starts.

For critical operations, use the **Transactional Outbox Pattern**.

Within one database transaction: 1. Approve complaint. 2. Update
complaint state. 3. Insert an outbox event, e.g. `ComplaintApproved`.

Commit. A separate dispatcher publishes the event to Redis/Celery.

``` mermaid
flowchart TD
    A[Business Operation] --> B[Database Transaction]
    B --> C[Update Business Record]
    B --> D[Insert Outbox Event]
    C --> E[Commit]
    D --> E
    E --> F[Outbox Dispatcher]
    F --> G[Publish Task/Event]
    G --> H[Celery Worker]
    H --> I[Execute Operation]
```

If Redis is temporarily unavailable, the event remains stored and can be
retried. This prevents critical work from being lost because the queue
was unavailable at commit time.

Use an outbox where losing the event would leave a critical operation
stuck. Not every trivial background task needs one.

## 2.19 Error handling

Handle errors at the layer where their meaning is understood.

  Error                           Responsible layer
  ------------------------------- -----------------------------
  Invalid HTTP input              API validation
  Unauthenticated request         Authentication
  Unauthorized action             Authorization
  Invalid complaint transition    Domain
  Complaint not found             Application/domain
  Database connection failure     Infrastructure
  LLM provider failure            AI infrastructure/service
  Tool execution failure          Tool/application boundary
  Celery task failure             Worker/task execution
  Workflow failure                Workflow orchestration
  Notification delivery failure   Notification infrastructure

Infrastructure details should not leak to users.

Example: - Internal: PostgreSQL connection timeout - User response:
`503 Service Unavailable` with a safe, generic message - Logs: detailed
technical exception

Business errors should be clearly represented and translated into
appropriate API responses, such as invalid transition, technician
unavailable, approval expired, or resource access denied.

## 2.20 Idempotency and duplicate requests

An operation is idempotent when repeating it produces the same intended
result without duplicate effects.

Duplicates can occur because users double-click, mobile networks retry,
Celery retries, external providers resend events, and workflows retry
after failures.

Complaint creation through the agent tool/application use case uses a
durable operation idempotency key. The fallback `POST /api/v1/complaints` endpoint uses the client-supplied `Idempotency-Key` header with the same mechanism.

The backend records the key and result. A repeated request returns the
original result rather than creating a duplicate complaint.

Operations requiring idempotency consideration: - Complaint creation -
Approval recording - Technician assignment - Work-order creation -
Completion submission - Task scheduling - External notification delivery

The detailed mechanisms belong in database, API, and Celery documents.

## 2.21 AI execution boundaries

AI operations are unreliable computational operations. They can fail,
time out, hallucinate, return malformed output, produce unexpected tool
calls, exceed token limits, and incur variable latency/cost.

AI must not be inside critical database transactions.

AI outputs must be validated:

``` text
LLM output
      ↓
Schema validation
      ↓
Business validation
      ↓
Accepted / Rejected / Retry
```

Schema-valid output is not necessarily business-valid. A syntactically
valid technician ID may refer to an unavailable or unqualified
technician.

Depending on the operation, AI failure may trigger retry, request
additional information, escalation to admin, degraded operation, or
workflow failure with recorded reason.

Never silently convert AI failure into fabricated success.

## 2.22 Chat streaming

Streaming may improve perceived responsiveness.

``` text
Frontend sends message
        ↓
API starts agent execution
        ↓
LLM generates tokens
        ↓
API streams tokens
        ↓
Frontend renders progressively
        ↓
Agent completes
        ↓
Final message/tool results persisted
```

Tool execution complicates streaming. The system must distinguish
model-generated text, tool calls, tool results, and confirmed business
operations.

Do not stream a claim of successful action before the backend confirms
success.

Example:

``` text
AI: "Please read the card and press "Send report"."
Customer: presses the button
Backend: Complaint successfully created
Card: "You confirmed this. Our team has your report." and the reference
```

Streaming protocol and chat architecture are further specified in
Documents 05 and 09.

## 2.23 Backend security boundaries

Security is enforced by the backend regardless of frontend behavior or
AI output.

### Customer access example

A customer requests:

``` http
GET /api/v1/complaints/complaint_456
```

Backend validates: 1. Is the user authenticated? 2. Does the complaint
exist? 3. Does the customer own it or otherwise have access? 4. Is the
requested information permitted? 5. Are any fields restricted?

A valid UUID is not authorization.

### AI tools

Tools must not receive unrestricted access to records. Tool execution
operates with a defined identity and permission context.

``` text
AI tool invocation
        ↓
Authenticated conversation context
        ↓
Application use case
        ↓
Permission validation
        ↓
Business validation
        ↓
Execution
```

The agent cannot invent identities or elevate privileges by changing
arguments.

Detailed controls belong in Document 11.

## 2.24 Testing strategy by layer

  -----------------------------------------------------------------------
  Layer                   Test type               Example
  ----------------------- ----------------------- -----------------------
  API                     API tests               Invalid request returns
                                                  422

  Auth                    Security tests          Customer cannot access
                                                  another customer's
                                                  complaint

  Application             Unit tests              Use case coordinates
                                                  operations

  Domain                  Unit tests              Invalid complaint
                                                  transition rejected

  Repository              Integration tests       Query returns correct
                                                  records

  AI                      Evaluation/mocked tests Intent classification
                                                  and extraction

  Tool                    Integration tests       Tool invokes correct
                                                  use case

  Workflow                Workflow tests          Approval interrupt and
                                                  resumption

  Celery                  Task tests              Retry behavior and
                                                  idempotency

  Database                Integration tests       Transaction rollback on
                                                  failure

  System                  End-to-end tests        Complaint to approval
                                                  to assignment
  -----------------------------------------------------------------------

AI evaluations should cover correct and ambiguous intent,
missing/incorrect information, out-of-scope requests, prompt injection,
tool misuse, and unsupported technical claims.

AI evaluations and deterministic business-rule tests should remain
distinct.

## 2.25 Complete example: complaint approval

### Admin initiated

``` text
Admin UI
   ↓
FastAPI endpoint
   ↓
Authentication / Authorization
   ↓
ApproveComplaintUseCase
   ↓
Complaint domain validation
   ↓
Database transaction
   ├── Approval record
   ├── Complaint status update
   ├── Audit event
   └── Outbox event
   ↓
Transaction commit
   ↓
Outbox dispatcher
   ↓
Workflow resume task
   ↓
Celery worker
   ↓
LangGraph workflow
   ↓
Technical investigation
```

### AI initiated

The AI cannot approve the complaint, but it may initiate allowed
operations such as complaint creation or requesting an investigation.

``` text
Customer chat
   ↓
FastAPI chat endpoint
   ↓
Chat use case
   ↓
LangChain agent
   ↓
Tool invocation
   ↓
Application use case
   ↓
Domain validation
   ↓
Database transaction
   ↓
Confirmed result returned to agent
   ↓
Agent communicates result
```

Both paths reuse application logic. This is the benefit of separating
API, AI, application, and domain layers.

## 2.26 Architectural decisions

  --------------------------------------------------------------------------
  Decision              Chosen approach          Reason
  --------------------- ------------------------ ---------------------------
  Backend architecture  Layered modular          Clear
                        architecture             responsibility/dependency
                                                 boundaries

  API framework         FastAPI                  Async support and Python
                                                 ecosystem

  Business operations   Application use cases    Reusable orchestration

  Business rules        Domain layer             Independent of
                                                 infrastructure

  Data access           Repository/data-access   Isolate persistence
                        abstraction              

  Dependency injection  FastAPI dependencies +   Testability and
                        constructors             replaceability

  API operations        Thin endpoints           Avoid duplicated business
                                                 logic

  Database transactions Short, explicit          Data consistency
                        transactions             

  AI execution          Outside DB transactions  Avoid locks and long
                                                 transactions

  Background execution  Celery                   Distributed tasks, retries,
                                                 scaling

  Durable workflows     LangGraph persistence    Resume across interruptions

  Critical task         Transactional outbox     Prevent lost work
  scheduling            where needed             

  Errors                Layer-specific handling  Consistent, safe responses

  Idempotency           Protect critical         Safe retries and duplicates
                        operations               

  AI tools              Controlled application   Prevent business-logic
                        interfaces               bypass
  --------------------------------------------------------------------------

## 2.27 What this document does not cover

Not covered here: - Exact SQLAlchemy models - Database session and
transaction implementation - Repository interfaces for each module -
Exact use-case class names and signatures - Endpoint list -
Authentication implementation - Agent definitions - LangGraph workflow
definitions - Celery queues and worker configuration - Redis
configuration - Deployment architecture - Exception hierarchy -
Streaming protocol - Outbox implementation

These are specified in the corresponding documents (03 to 12).

## 2.28 Chat integration use cases

Use cases that connect chats and workflow events:

- `ResolveConversation`: get-or-create the actor's conversation for a
  complaint or work order, with access checked (Doc 09 §8.1).
- `CreateInformationRequest` and `SubmitInformationResponse`: the only
  writers of information requests and responses (Doc 03 §4.16).
- Card posting (internal): the use case that makes a business change posts
  the matching card in the same transaction, also a `status_update` card
  (ADR 0009, decision 19). `move_complaint` posts the status cards, `ask`
  the questions, and nothing else does.

The workflow and the chat agents never call each other. The workflow
creates requests through use cases and sleeps; the chat agent collects the
answer and submits it through a tool; the outbox wakes the workflow
(Doc 06 §6.4).

## 2.29 Setup data use cases and technician eligibility

**Use cases.** These are the only writers of setup data (Doc 03 §4.17). The admin screens (REST) and CSV import call the same use cases, so one set of rules applies to both. Each one checks the permission (`setup:manage`, or `availability:update_own` for a technician's own time off), takes the organization from the trusted context, writes an audit event, and is idempotent where it creates records. No agent tool calls them (Doc 04 §9).

- **Catalogs:** `UpsertSkill`, `UpsertRegion`, `UpsertAssetType`, `SetAssetTypeSkills`. Deactivating an entry is an upsert with `active = false`.
- **Technicians:** `UpsertTechnician`, `SetTechnicianSkills`, `SetTechnicianRegions`, `SetTechnicianWorkHours`, `AddTechnicianTimeOff`, `CancelTechnicianTimeOff`. Switching a technician off is an upsert with `status = inactive`: it is refused while the technician has open assignments, and it changes the profile, not the sign-in. `AddOwnTimeOff` and `CancelOwnTimeOff` are the technician's own versions.
- **Customers and assets:** `UpsertCustomerAccount`, `UpsertContact` (creates an `invited` user and the membership), `ChangeContactStatus`, `UpsertAsset`. Deactivating a customer and retiring an asset are upserts of the `status`, and both can be undone.
- **Reading** (`setup:read`; `application/setup/read.py`): one use case for each list and detail of Doc 09 §26, and `GetSetupStatus`, whose rules are in `domain/setup/readiness.py`.
- **What is not given stays as it is** (ADR 0008). An input field has a value, is empty and clears the field, or is `KEEP`. A new record needs at least its natural key and its required fields.
- **One transaction for several steps** (ADR 0008). Each use case is a permission check and a transaction around a `save_...` function. CSV import calls these functions, because one row can need several of them.
- **How an upsert works** (ADR 0006). A record is found by its ID or by its natural key (Doc 03 §4.17). `create_only` refuses an existing one with `CODE_IN_USE`, and `expected_version` refuses a stale one. Saving the same values again writes nothing. The result says `created`, `updated`, or `unchanged`, plus warnings. Codes never change. The email of an existing person never changes, and their name and phone change only before the first sign-in and while no other organization knows them.
- **Invitations:** `InviteUsers` (one or many; saves the invitations and an outbox event in one transaction), `ResendInvitation`, `RevokeInvitation`, `ListInvitations`, `ClaimInvitation` (first sign-in; Doc 04 §5). Workers run `SendRequestedInvitation`, `RevokeAtProvider`, `ExpireInvitations`, and `ResumeInvitations` (Doc 08 §14.2). What can be done with an invitation in each state is in `domain/organizations/invitations.py`.
- **Imports** (`application/imports/`): `CreateImport`, `CommitImport`, `CancelImport`, and the reading ones. Workers run `ValidateImport`, `ApplyImport`, `ExpireImports`, `ResumeImports`, and `PurgeImports`. What a row means is in `rows.py`: it becomes the inputs of the same `save_...` functions. The check and the apply run the same code, and the check does not commit. See Doc 08 §13.1 and Doc 09 §26.6.
- **A person who is already known** gets the name and phone of the new record too, if they may be edited. Otherwise saving the same values twice would change something. Nobody is told about it, because that would say that the person has an account.
- **Files** go through the port `FileStorage` (`application/files.py`): save, read, and delete by a key that the server makes. The first implementation is a folder that the API and the workers share (`STORAGE_FOLDER`). Photos and files use it from `application/evidence`: the upload use cases, `use_files` for forms that name drafts, the reads, and the cleanup (Doc 09 §12.4). The repository `SqlEvidenceRepository` holds the visibility rule, so no use case can forget it.
- **Work orders:** `SetWorkOrderRequiredSkills` (admin, `assignment:propose`; allowed until the assignment is approved).

**The work** (Phase 3, Part C; `application/work_orders/` and `application/reviews/`).

- **Workflow steps:** `CreateWorkOrder` (`work_order:create`), and with `lifecycle:advance` `PrepareAssignmentReview`, `RequestCompletionDetails` (the form of `CreateInformationRequest` for an incomplete report), and `FinalizeWorkOrder`. Each one takes the ID of its event as the idempotency key and checks that the complaint is still where the step expects it.
- **Admin:** `ApproveAssignment`, `RejectAssignment`, `ReleaseAssignment`, `AcceptReport`, `RequestReportChanges`. `AcceptReport` also saves the report for the customer (`application/completion_reports/`, ADR 0015); `ListCompletionReports` reads it.
- **Technician** (`work_order:update_assigned`): `StartWork`, `AddWorkUpdate`, `SubmitCompletion`, and `SubmitInformationResponse` for their questions. All of them lock the complaint and then read the assignment again, because a technician who waited for the lock may have been released.
- `ApproveAssignment` locks the technician's row, so two jobs at the same moment cannot pass the cap, and shares the lock that membership changes take, so nobody's access is switched off while they get a job.

**Eligibility.** `find_eligible_technicians(requirements)` in `application/assignments/` loads the facts and applies the deterministic rules in `domain/technicians/eligibility.py`. It uses no LLM. The requirements are the organization, the work order (its required skills and its asset's region), an optional time window (the work order's scheduled window, if set), and optional excluded technician IDs. A technician is eligible when all of these hold:

1. The technician profile, the user, and the organization membership are all active.
2. The technician holds every `required` skill, and none of those skills has expired. `valid_until` is the last day that counts, on the technician's own calendar, and it must reach the last day of the window if one is set.
3. If the asset has a service region, the technician covers it. If the asset has no region, region is not checked.
4. The technician has working hours defined. Without a window, they are not on time off now. With a window, only the window is checked: it falls inside one unbroken working period in their time zone and does not overlap time off.
5. The technician's open assignments (`approved` or `active`) are below their cap (`max_active_jobs`, else the organization default, else no cap).

Technicians who are not eligible are returned too, each with every reason against them, so an admin can see why. The result has the warning `no_required_skills` when the job needs no skill, because almost everyone then looks suitable.

`preferred` skills never remove anyone. They only help ranking and appear in the reasons. Each candidate comes back with facts the AI and the admin can read: matched required skills, preferred skills held with proficiency, region match, open jobs against the cap, the next time they are on shift, and warnings such as `no_work_hours` or `no_regions`.

The backend filters, the AI ranks only this set, and the admin decides. The same function is called by the `recommend_technician` node (Doc 06), by the admin queries behind `list_technicians` and `get_technician_availability` (Doc 09 §15), and again by the assignment-decision use case at commit time (Doc 03 §9). If the set is empty, see Doc 06 §5.3.

## 2.30 Closing-the-loop use cases

These use cases handle the end of a complaint's life: confirmation, reopen, cancellation, and duplicates (Doc 03 §4.18). Each one locks the complaint row, checks the current status and version, checks the permission and account scope, writes an audit event, and writes its outbox event in the same transaction. They are idempotent. No agent can call them without the confirmation rules in Doc 04 §9.

- **`CheckSimilarComplaints`** (query). Applies the possible-duplicate rule in Doc 03 §4.18 and returns candidates with the actions allowed on each (`add_note`, `reopen`).
- **`CreateComplaint`**. Unless `confirm_not_duplicate` is true, it runs the possible-duplicate rule first. If it finds candidates, it creates nothing and returns `possible_duplicate` with the candidates. The server enforces this, so it holds even if an agent skips the check. It also accepts `follow_up_of_complaint_id`, which must be a completed complaint of the same account. The rule leaves that one out and checks all others.
- **`AddComplaintNote`**. Adds a note to an open complaint of the caller's account.
- **`CancelComplaint`** (customer) and **`CancelComplaintByAdmin`**. They cancel, following the status table in Doc 03 §4.18. If a customer cancels after work has started (`in_progress` or `awaiting_completion_details`, or an earlier status after a release; ADR 0006), the use case creates a `cancellation_request` approval request and a pinned admin card instead, and returns `cancellation_requested`. Otherwise it applies the cancel effects in one transaction (Doc 03 §4.18) and writes `ComplaintCancelled`. If the status changed between the tap and the transaction, the status at commit decides (Doc 03 §9): an old `expected_version` never cancels, but a customer can still ask. A second request while one is open is refused (`CANCELLATION_ALREADY_REQUESTED`).
- **Cancellation request decision** (`ApproveCancellation`, `RejectCancellation`). Neither is possible while a report is under review. `approve` applies the same cancel effects. `reject` keeps the work going and tells the customer why.
- **`MarkComplaintDuplicate`**. Admin only. It is `CancelComplaintByAdmin` with reason `duplicate` and a required `duplicate_of` complaint in the same customer account. It locks both complaints in the order of their IDs, so two complaints never become duplicates of each other.
- **`ConfirmResolution`**. A member of the customer account says fixed or not fixed, from the chat card, the complaint screen, or the tool. `fixed` completes the complaint (`closed_by = customer`) and writes `ComplaintCompleted`. `not_fixed` calls `ReopenComplaint`.
- **`ReopenComplaint`**. Allowed from `awaiting_customer_confirmation`, or from `completed` within `reopen_window_days` when the complaint was closed by the customer or by timeout. A reason is required. After the window it fails with `ReopenWindowClosed`. It applies the reopen effects in one transaction and writes `ComplaintReopened`.
- **`CompleteComplaintByTimeout`**. System actor, run by the scheduled task in Doc 08 §14.3. It expires the open confirmation request, completes the complaint (`closed_by = system_timeout`), and writes `ComplaintCompleted`.
- **`StartWorkflowRun`** and **`EndWorkflowRun`**. Called by the workflow when an event arrives (Doc 08 §6.3). The complaint and the run number are the key, so an event that comes twice, or too late, starts nothing.
- **Workflow and review use cases.** `FinalizeWorkOrder` (called by the workflow) sets the work order to `completed` and the complaint to `awaiting_customer_confirmation`, and creates the `resolution_confirmation` request in the same transaction. `RejectAssignment` and `ReleaseAssignment` write an outbox event, so that the workflow prepares a new assignment review (ADR 0006). The review-decision use case, when it rejects a `reopen` review, returns the complaint to `completed`.

**Domain transitions** added to §2.5 are listed there. Anything else raises the usual invalid-transition error.

### Notifications in the app (Phase 11, Part C, ADR 0015)

- **`application/notifications/notify.py`** writes them, in the transaction of the change. Only the functions that every change goes through call it: `move_complaint`, `create_assignment`, `move_assignment`, `open_review` and `move_review` in `application/lifecycle.py`, `ask` for questions, and `ReportBlocker`. Who hears of what is one table in `domain/notifications/rules.py`.
- **`ListNotifications`**, **`CountUnreadNotifications`**, **`MarkNotificationRead`**, **`MarkAllNotificationsRead`** (`notification:read_own`). A person reads and marks only their own.
- **`DeleteOldNotifications`**. System actor, run by the scheduler (Doc 08 §14). It deletes them after 90 days.

### Emails and reminders (Phase 11, Part D, ADR 0015)

- **`notify.py`** also saves the email of a notification, with its event, when `domain/notifications/emails.py` says that this person gets one.
- **`SendEmail`** and **`ResumeEmails`** (Doc 08 §14.4). Only a worker and the scheduler run them. The provider is behind the interface `EmailSender`, so a setting can exchange it. The words are in `email_texts.py`.
- **`SendReminders`** (`information_request:remind`). System actor, run by the scheduler. One reminder for a question to a customer.
- **`SwitchEmails`** (`notification:read_own`). For the person themselves.
- **`ListFailedEmails`** (`setup:read`) and **`SendEmailAgain`** (`user:manage`, audited as `email.requested_again`).

## 2.31 Final summary

FieldOps AI uses a layered modular backend:

-   **API:** Receives requests, validates input, authenticates, invokes
    use cases.
-   **Application:** Coordinates use cases and operations.
-   **Domain:** Enforces business rules and valid transitions.
-   **Infrastructure:** Implements databases, LLMs, Redis, storage,
    notifications, integrations.
-   **Execution:** Runs FastAPI processes, Celery workers, and
    persistent workflows.

**Dependency principle:** External technologies and interfaces depend on
business logic. Business logic should not depend on technology details.

**Execution principle:** Short requests execute synchronously. Expensive
operations run asynchronously. Processes waiting for humans persist
state and resume when decisions arrive.
