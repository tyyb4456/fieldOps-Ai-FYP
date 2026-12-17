# 01. System Architecture and Component Boundaries

**Project:** FieldOps AI --- Autonomous Field-Service Coordination
Platform\
**Status:** Draft --- Architectural foundation

## 1.1 Purpose

FieldOps AI converts unstructured service requests into structured
complaints, investigates technical problems, coordinates technician
assignment, manages approvals, and tracks service execution through
completion.

The platform combines conventional software systems with AI
capabilities.

**Central principle:** AI handles interpretation, reasoning,
communication, and recommendations. The backend owns business rules,
permissions, data integrity, and execution of approved operations.

The AI is not the system itself. It is one subsystem operating inside a
system with defined boundaries.

## 1.2 System goals

The architecture must support:

1.  Customer interaction through a conversational interface.
2.  Complaint detection and structured information collection.
3.  Complaint creation and lifecycle management.
4.  Admin approval and rejection.
5.  Technical investigation using documents and service history.
6.  Technician recommendation and assignment.
7.  Human approval of technician assignment.
8.  Technician interaction and work execution.
9.  Completion verification and report generation.
10. Customer and admin notifications.
11. Persistent workflows that can pause for hours or days.
12. Secure multi-user access with appropriate permissions.
13. Auditability of decisions and operational actions.
14. Background execution of expensive or asynchronous tasks.
15. Future integrations without redesigning the entire system.
16. Strict organization-level tenant isolation across all operational
    data.
17. Role-based conversations (general and entity-linked) for customers,
    technicians, and admins on the same backend rules.

## 1.3 Architectural style

**Chosen approach: modular monolith with asynchronous workers and
persistent workflow orchestration.**

Initially, business domains are deployed as one backend application
while maintaining strict internal module boundaries. AI-heavy and
background work runs in separate worker processes.

### Why not microservices initially?

Our domains---customers, complaints, assets, technicians, work orders,
approvals, AI workflows, and notifications---share operational data and
transactional relationships.

Premature microservices would add network failures, distributed
transactions, deployment complexity, data-consistency challenges, and
more service-to-service security.

We can split modules into services later if scaling, team ownership,
deployment independence, or isolation genuinely requires it.

## 1.4 High-level architecture

``` mermaid
flowchart TD
    U[Customers] --> UI["React Web App - Vite (all roles)"]
    T[Technicians] --> UI
    A[Admins] --> UI

    UI --> API[FastAPI Backend]

    API --> AUTH["Authentication & Authorization (Clerk + backend policy)"]
    API --> CORE[Business Application Layer]

    CORE --> COMP[Business Modules]
    CORE --> AI[AI Orchestration Layer]
    CORE --> WF[Workflow Orchestration]

    COMP --> DB[(PostgreSQL)]
    AI --> LLM[LLM Provider]
    AI --> RAG[RAG / Knowledge Retrieval]
    RAG --> DB
    RAG --> DOC[Document Storage]

    WF --> CP[Workflow Checkpoint Storage]
    DB --> OUT[Transactional Outbox Dispatcher]
    OUT --> Q[Redis / Task Broker]

    Q --> CW[Celery Workers]
    CW --> AI
    CW --> WF
    CW --> DB

    API --> NOTIF[Notification System]
    CW --> NOTIF

    NOTIF --> U
    NOTIF --> T
    NOTIF --> A

    EXT[External Systems] <--> API
```

This is conceptual. Detailed module boundaries and interactions will be
defined in subsequent documents.

## 1.5 System components

  ---------------------------------------------------------------------
  Component                          Responsibility
  ---------------------------------- ----------------------------------
  Frontend                           User interaction and presentation

  API Layer                          HTTP communication and request
                                     handling

  Authentication & Authorization     Identity, roles, permissions,
                                     access control

  Application Layer                  Use-case execution and
                                     coordination

  Business Domain Modules            Operational rules and business
                                     entities

  AI Orchestration                   LLM interaction, agents, tools,
                                     reasoning

  Workflow Orchestration             Durable lifecycle management and
                                     human interruptions

  Knowledge / RAG                    Document ingestion, retrieval,
                                     contextual knowledge

  Database                           Persistent operational data

  Task Queue & Workers               Asynchronous and
                                     resource-intensive execution

  Notification System                Deliver messages and alerts

  File Storage                       Photos, documents, reports and
                                     attachments

  Observability                      Logs, metrics, tracing, errors,
                                     monitoring
  ---------------------------------------------------------------------

## 1.6 Component boundaries

### A. Frontend --- React web app (Vite)

Responsibilities: - Customer chat interface - Admin dashboard -
Complaint approval interface - Technician assignment approval
interface - Technician work-order interface - Completion submissions -
Status visualization - File/photo uploads - Notifications - Responsive,
mobile-first UX

Not responsible for business validation, permissions, technician
assignment decisions, workflow execution, authoritative complaint
status, or privileged LLM access.

The frontend communicates through defined API contracts. One responsive
React web app (React + Vite + TypeScript) serves customers, technicians,
and admins; role-aware navigation is driven by backend-provided role and
permission data. Phones get mobile-first layouts and desktops get denser
admin layouts from the same codebase; there is no native app in the MVP
(Document 10 §3.1, ADR 0001).

### B. API Layer --- FastAPI

Responsibilities: - Receive HTTP requests - Validate request
structures - Authenticate requests - Enforce access control - Route
requests to application use cases - Return responses - Handle streaming
where needed - Accept uploads - Initiate background work - Expose API
contracts

The API is an entry point, not the home of complex business logic.

Typical request flow:

``` text
HTTP Request
    ↓
API Endpoint
    ↓
Validation & Authentication
    ↓
Application Use Case
    ↓
Business Logic
    ↓
Persistence / Workflow / AI
    ↓
HTTP Response
```

### C. Authentication & Authorization

Responsibilities: - Authenticate users - Identify accounts and roles -
Validate sessions/tokens - Enforce permissions - Protect resources -
Prevent unauthorized access to complaints, work orders, documents, and
actions

Initial roles: Customer, Technician, Admin.

Authentication answers: **Who is making this request?**

Authorization answers: **Is this user permitted to perform this action
on this resource?**

This component is independent of AI decisions. AI cannot grant
permissions or approve its own actions.

### D. Application Layer

Coordinates use cases, such as: - Submit complaint - Approve or reject
complaint - Request technician recommendation - Approve technician
assignment - Assign technician - Submit work completion - Generate
completion report

Example approval use case:

1.  Validate authenticated admin.
2.  Check admin permission.
3.  Load complaint.
4.  Validate current status.
5.  Record approval and transition complaint status (one transaction).
6.  Write audit record and outbox event in the same transaction.
7.  Commit and return the response.
8.  The outbox dispatcher resumes the relevant workflow asynchronously
    through Celery.
9.  Customer notification is sent from the outbox event.

The application layer coordinates; domain modules enforce business
rules.

### E. Business Domain Modules

**Complaint Management** owns complaint records, lifecycle, status,
customer complaint details, validation, approval state, and complaint
history.

**Asset Management** owns customer equipment/assets, identifiers,
models, specifications, installation and warranty information, and
asset-customer relationships.

**Technician Management** owns technician profiles, skills,
certifications, availability, workload, service regions, and
eligibility.

**Work Order Management** owns approved work orders, requirements,
assignments, job status, execution records, and completion information.

**Approval Management** owns approval requests, decisions, approver
identity, rejection reasons, history, and pending approval state.

**Service History** owns or provides access to historical repairs,
complaints, service records, diagnoses, replaced parts, and outcomes.

These modules own operational facts. AI may propose changes, but backend
logic validates and commits them.

Setup data (skills, regions, asset types, technicians, customers, assets) is entered by admins through screens and CSV import, never by AI.

### F. AI Orchestration Layer

Technology: LangChain, LLM integrations, tools, structured outputs.

Responsibilities: - Understand natural-language messages - Identify
intent - Ask clarifying questions - Extract structured complaint
information - Retrieve technical knowledge - Investigate technical
problems - Recommend possible solutions - Recommend technicians using
context - Communicate with customers, admins, technicians - Generate
completion reports - Invoke controlled backend tools

AI may interpret complaints, recommend priority, identify possible
causes, suggest technicians, summarize evidence, and request missing
information.

AI must not independently approve complaints, grant permissions,
arbitrarily modify business records, bypass technician eligibility,
confirm unauthorized assignments, mark jobs complete without required
evidence, or fabricate inspection results.

Tool calls are requests for operations; the backend validates and
executes them.

### G. Workflow Orchestration Layer --- LangGraph

Responsibilities: - Manage multi-step complaint workflows - Maintain
workflow state - Control execution paths - Track progress - Pause and
resume - Handle human approval interruptions - Manage failure/retry
paths - Coordinate AI steps with deterministic operations

The workflow manages the process, not the operational database.

``` mermaid
flowchart TD
    S[Complaint Created] --> V[Verify Review Request]
    V --> A[Wait for Admin Decision]
    A -->|Rejected| N[Notify and End]
    A -->|Request changes| RC[Await Customer Info]
    RC --> V
    A -->|Approved| WO[Create Work Order]
    WO --> I[Technical Investigation]
    I --> R[Technician Recommendation]
    R --> H[Assignment Approval]
    H -->|Rejected, under retry cap| R
    H -->|Rejected, cap reached| M[Manual Assignment by Admin]
    M --> H
    H -->|Approved| AS[Assign Technician]
    AS --> E[Technician Executes]
    E --> CV[Validate Completion Details]
    CV -->|Incomplete| E
    CV -->|Complete| F[Generate Report Draft]
    F --> CR[Admin Report Review if required]
    CR -->|Changes requested| E
    CR -->|Accepted| FIN[Finalize Work Order]
    FIN --> CC[Ask Customer: Is it fixed?]
    CC --> END[End of run]
    CC -.->|Fixed, or no reply in 7 days| DONE[Complaint completed]
    CC -.->|Not fixed| RO[Reopen: new admin review and new run]
    DONE -.->|Reopen within the window| RO
```

Rejection is terminal; `request_changes` sends the complaint back to the
customer and reopens review as a new version. Assignment rejections are
capped by policy, after which the admin selects a technician manually.
Statuses are defined in Document 03 §4.6.

The run ends after asking the customer "Is it fixed?". The
answer, the automatic close, and a reopen are handled by use cases, and a
reopen starts a new run (Doc 06 §5.4). Customers can also cancel before
work starts or ask to cancel after, and the same problem reported twice is
caught at intake (Doc 03 §4.18).

Human waits may last hours or days. Workflow state must be persisted; no
process should remain alive simply waiting for an approval.

### H. Knowledge and RAG

Responsibilities: - Ingest technical documents - Process manuals and
documentation - Extract text - Chunk documents - Generate embeddings -
Store searchable knowledge - Retrieve relevant information - Provide
citations/source references - Support technical investigation

Sources may include equipment manuals, troubleshooting guides,
manufacturer documentation, internal maintenance procedures, historical
service records, and technical reports.

RAG supplies information to AI. It does not own complaint lifecycle or
assignment. Retrieved information is evidence, not guaranteed truth; AI
should communicate uncertainty and distinguish documented facts from
inference.

### I. Database --- PostgreSQL

Responsibilities: - Store authoritative operational records - Maintain
relationships - Enforce data integrity and constraints - Support
transactions - Store complaint/work-order state - Store approvals and
audit records - Store user and asset information

pgvector supports vector retrieval where appropriate.

The database is authoritative for facts such as approval status,
technician assignment, work-order status, asset ownership, and
technician qualifications. Conversational memory is not a substitute.

### J. Task Queue and Background Workers --- Celery + Redis

Responsibilities: - Execute background jobs - Run long AI operations -
Process document ingestion - Generate embeddings - Generate reports -
Execute retries - Handle asynchronous work - Avoid blocking HTTP
requests

Examples: technical investigation, RAG ingestion, document processing,
report generation, AI analysis, notification delivery, and scheduled
tasks.

FastAPI receives requests. Celery workers execute background tasks.
LangGraph persists and orchestrates workflow progression. These are
complementary.

### K. Notification System

Responsibilities: - Customer notifications - Admin approval alerts -
Technician assignment alerts - Status updates and reminders - Completion
report delivery

Initial channels: in-app, email, and push notifications; WhatsApp and SMS are deferred (Doc 12 §3.4).

The notification system delivers messages; it does not decide business
outcomes. Notification failure should not silently undo an approved
complaint.

### L. File Storage

Stores photographs, equipment images, manuals, attachments, completion
evidence, and generated reports.

Database records store file metadata and references. Large binary files
generally live in object/file storage rather than relational rows.

### M. Observability

Responsibilities: - Application logs - Error tracking - Request
tracing - Workflow monitoring - AI execution monitoring - Task
monitoring - Latency measurement - Token/cost tracking - Failure alerts

Distinguish API failures, business-operation failures, AI failures,
workflow failures, worker failures, and external-integration failures.
AI success does not necessarily mean the business operation succeeded.

## 1.7 Component ownership and interaction rules

1.  **Database owns operational truth.** Conversation, workflow, and
    frontend state are not authoritative operational records.
2.  **Business modules own business rules.** Eligibility, status
    transitions, authorization, and assignment constraints are enforced
    by backend logic, not merely prompts.
3.  **AI cannot bypass application use cases.** Tools call controlled
    application operations, not unrestricted database access.
4.  **Workflow orchestration owns process progression.** Workflow
    decides which step is next; business modules validate operations;
    database transactions commit changes.
5.  **Human approvals are real business records.** Record what was
    approved, who, when, action/version, and rejection reason if
    applicable.
6.  **Background jobs are not the source of truth.** Tasks can fail,
    retry, or run more than once. Important operations must tolerate
    retries and duplicates.
7.  **Components communicate through explicit interfaces.** Avoid direct
    manipulation of another module's private tables or internals.

## 1.8 AI vs deterministic responsibilities

  -----------------------------------------------------------------------
  Responsibility         AI                     Deterministic backend
  ---------------------- ---------------------- -------------------------
  Understand customer    Yes                    ---
  messages                                      

  Extract complaint      Yes                    Validate extracted data
  details                                       

  Ask clarifying         Yes                    Track required fields
  questions                                     

  Detect complaint       AI-assisted            Enforce creation rules
  intent                                        

  Suggest priority       Recommend              Validate rules/values

  Technical              Reason                 Supply controlled
  investigation                                 data/tools

  Retrieve manuals       Request retrieval      Execute retrieval

  Recommend technician   Reason/rank candidates Filter
                                                eligibility/constraints

  Approve complaint      No                     Record authorized
                                                decision

  Approve assignment     No                     Record authorized
                                                decision

  Assign technician      Request                Validate and commit

  Generate messages      Draft                  Deliver through approved
                                                channel

  Completion review      Assess evidence        Enforce completion
                                                requirements

  Generate report        Yes                    Persist and distribute

  Permissions            No                     Enforce

  Data integrity         No                     Enforce
  -----------------------------------------------------------------------

### Technician recommendation example

``` text
Complaint requirements
        ↓
Backend filters eligible technicians
        ↓
Eligible candidates
        ↓
AI evaluates contextual suitability
        ↓
Recommendation
        ↓
Admin approval
        ↓
Backend validates approval
        ↓
Assignment committed
```

The deterministic layer rejects technicians who are unavailable,
unqualified, missing required certifications, overloaded beyond
constraints, or outside applicable service restrictions. AI can rank
eligible candidates but cannot make an ineligible candidate eligible.

## 1.9 Request and execution lifecycles

### A. Synchronous request

For quick operations such as fetching complaint details, submitting
simple forms, recording approval, or checking availability.

``` mermaid
sequenceDiagram
    participant User
    participant Frontend
    participant API
    participant App
    participant DB

    User->>Frontend: Request
    Frontend->>API: HTTP request
    API->>App: Execute use case
    App->>DB: Read/write
    DB-->>App: Result
    App-->>API: Result
    API-->>Frontend: Response
    Frontend-->>User: Display
```

### B. Asynchronous AI operation

For long or resource-intensive work requested by a user (report generation, document ingestion). Technical investigation is not requested this way: it is a lifecycle-graph node started from the outbox (Document 06).

``` mermaid
sequenceDiagram
    participant User
    participant API
    participant DB
    participant Broker as Redis
    participant Worker
    participant AI

    User->>API: Request long-running operation (report, ingestion)
    API->>DB: Save operation state
    API->>Broker: Enqueue task
    API-->>User: Accepted / processing
    Broker->>Worker: Deliver task
    Worker->>AI: Execute operation
    AI-->>Worker: Result
    Worker->>DB: Persist results/state
```

The frontend can poll, subscribe to events, or be notified when
processing completes.

### C. Durable workflow with human interruption

``` mermaid
sequenceDiagram
    participant API
    participant Workflow
    participant DB
    participant Admin
    participant Worker

    Worker->>Workflow: Start workflow (ComplaintCreated outbox event)
    Workflow->>DB: Persist checkpoint and state
    Workflow->>DB: Verify review request (created by CreateComplaint)
    Workflow-->>Worker: Checkpointed at interrupt; task exits
    DB-->>Admin: Outbox notification - pending approval

    Note over Workflow: Persisted; no worker waits idle

    Admin->>API: Approve complaint
    API->>DB: Validate; record decision + outbox event (one transaction)
    API-->>Admin: Decision recorded
    DB->>Worker: Outbox dispatcher enqueues resume task
    Worker->>Workflow: Resume checkpoint
    Workflow->>Workflow: Continue
```

A workflow waiting for a human must not consume a continuously running
process. Persist state, end execution, and resume when a valid event
arrives.

## 1.10 Deployment boundary

``` text
                 ┌─────────────────────┐
                 │      Frontend       │
                 │  React Web App (SPA)│
                 └──────────┬──────────┘
                            │
                 ┌──────────▼──────────┐
                 │   FastAPI Server   │
                 │    API Process     │
                 └──────────┬──────────┘
                            │
           ┌────────────────┼────────────────┐
           │                │                │
   ┌───────▼────────┐ ┌─────▼─────┐ ┌────────▼────────┐
   │ PostgreSQL     │ │   Redis   │ │ File Storage    │
   │ Operational DB │ │   Broker  │ │ Documents       │
   └────────────────┘ └─────┬─────┘ └─────────────────┘
                            │
                 ┌──────────▼──────────┐
                 │   Celery Workers   │
                 │ AI / RAG / Reports  │
                 │ Notifications        │
                 └─────────────────────┘
```

LangGraph lifecycle graphs execute only inside Celery workers, never in
the API process; they use persistent PostgreSQL-backed checkpoints.
Conversational agents (LangChain) run in the API process so responses can
stream. We are not
prematurely splitting business modules into independently deployed
microservices.

## 1.11 Preliminary repository boundaries

``` text
fieldops-ai/
├── frontend/              # React + Vite web app: customer, technician, admin (Doc 10 §5)
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── application/
│   │   ├── domain/
│   │   │   ├── complaints/
│   │   │   ├── assets/
│   │   │   ├── technicians/
│   │   │   ├── work_orders/
│   │   │   ├── approvals/
│   │   │   ├── conversations/
│   │   │   ├── organizations/
│   │   │   └── service_history/
│   │   ├── ai/
│   │   ├── workflows/
│   │   ├── knowledge/
│   │   ├── infrastructure/
│   │   ├── workers/
│   │   ├── common/
│   │   └── main.py
│   ├── tests/
│   └── migrations/
├── .docs/                 # architecture documents and ADRs (.docs/adr/)
├── spikes/                # Phase 0.5 throwaway prototypes (never imported by backend/)
├── docker-compose.yml
└── README.md
```

Document 02 §2.9 holds the canonical backend layout, dependency direction, request lifecycle, and internal interfaces.

## 1.12 Architectural decisions

  -----------------------------------------------------------------------
  Decision              Chosen approach       Reason
  --------------------- --------------------- ---------------------------
  Overall architecture  Modular monolith      Simpler deployment, clear
                                              boundaries

  Backend               FastAPI               Python ecosystem and async
                                              API

  Frontend              React + Vite (web,    One mobile-first responsive
                        shadcn/ui, Tailwind)  app for all roles (customer,
                                              technician, admin)

  Operational database  PostgreSQL            Transactions and relational
                                              integrity

  Vector search         pgvector              Vector search integrated
                                              with relational data

  AI framework          LangChain             Agents, tools, model
                                              integrations, structured
                                              outputs

  Workflow engine       LangGraph             Stateful execution,
                                              persistence, interrupts

  Background execution  Celery                Distributed tasks, retries,
                                              worker scaling

  Broker                Redis                 Task transport

  Knowledge retrieval   RAG                   Ground investigation in
                                              documents

  Human approval        Backend-controlled    Humans govern consequential
                        HITL                  operations

  AI/business boundary  Strict separation     AI cannot bypass
                                              operational rules

  Deployment            API + worker          Scale web and background
                        processes             work independently

  Authentication        Clerk                 Delegated identity; backend
                                              owns authorization

  Multi-tenancy         Organization-scoped   Tenant = service
                        rows                  organization

  Async dispatch        Transactional outbox  No lost events between
                                              commit and enqueue
  -----------------------------------------------------------------------

These are current decisions and may be revised if a genuine requirement
or technical constraint justifies it.

## 1.13 Topics covered by other documents

  ---------------------------------------------------------------------
  Topic                              Document
  ---------------------------------- ----------------------------------
  Backend modules, request           02\. Backend Architecture and
  lifecycle, dependency injection    Request Lifecycle

  Tables, relationships, migrations, 03\. Database Design
  indexes                            

  JWT, sessions, roles, permissions, 04\. Authentication and
  resource access                    Authorization

  Agents, tools, prompts,            05\. AI Architecture and Agent
  responsibilities                   Responsibilities

  Graphs, nodes, edges, state,       06\. LangGraph Workflow and State
  interrupts                         Design

  Chunking, embeddings, ingestion,   07\. RAG Architecture and
  retrieval, citations               Knowledge Ingestion

  Task definitions, retries, queues, 08\. Celery Background Execution
  worker configuration               

  Endpoint definitions, schemas,     09\. API Contracts
  error responses                    

  UI structure, routes, state,       10\. Frontend Architecture and
  mobile UX                          Mobile-First UX

  Threat model, failure handling,    11\. Security, Reliability,
  testing, monitoring                Observability, and Testing

  Development sequence and           12\. Implementation Plan
  milestones                         
  ---------------------------------------------------------------------

## 1.14 System invariants

1.  No operational action without backend validation.
2.  AI-generated decisions cannot bypass authorization.
3.  Approval decisions must be recorded and auditable.
4.  Workflow state must survive application restarts.
5.  Background tasks must tolerate retries and duplicate delivery.
6.  Operational database records are authoritative.
7.  Technical conclusions distinguish evidence from uncertainty.
8.  Customer, admin, and technician data must be access-controlled.
9.  AI tools expose controlled operations, not unrestricted system
    access.
10. The frontend cannot enforce security or business rules by itself.
11. Notification failure must not corrupt business state.
12. A workflow waiting for a human must not occupy a continuously
    running worker.
13. Important operations have explicit ownership and interfaces.
14. Complexity is added only when justified by a real requirement.
15. Every operational record is scoped to an organization; cross-organization
    access is denied by default.
16. State changes that trigger asynchronous work write an outbox event in
    the same transaction.

## 1.15 Role-specific conversations

FieldOps AI supports separate conversational experiences for **customers, admins, and technicians**. They are role-specific configurations built on one shared agent runtime, not three unrelated AI codebases. The shared runtime supplies model integration, tool execution, streaming, structured outputs, error handling, and observability. The configuration supplies the role's prompts, context assembly, and tool allowlist.

**Scopes.** Admin and technician assistants support entity-specific conversations and general operational conversations. A conversation does not require a complaint or work-order link.

-   `general`: role-scoped operational assistance without a required linked entity.
-   `complaint`: focused on a complaint. The link is required once the complaint exists.
-   `work_order`: focused on a work order. The link is required.
-   `knowledge`: knowledge and troubleshooting, optionally associated with an asset or work order.

These scopes are final. Conversations persist a `scope` enum, `purpose` is an optional UX tag, and the agent role is derived server-side from the authenticated actor (Document 03 §4.4).

**General assistants.**

-   The **General Admin assistant** queries organization-scoped operational data (approval queues, complaint lists and statistics, overdue items, unassigned complaints, work orders, technician availability, and summaries) and may start permitted actions through tools.
-   The **General Technician assistant** queries the authenticated technician's own work, schedule, overdue, pending, and completed jobs, work-order history, and authorized technical knowledge. It may support permitted job actions only when a specific work order is identified and backend validation succeeds.

**Conversation and lifecycle workflow are separate.**

-   Conversational agents handle messages, clarifications, reasoning, and authorized tool calls.
-   Application use cases perform and validate business operations.
-   The complaint LangGraph workflow coordinates lifecycle stages, durable progress, and human-decision interruptions.
-   Persisted business events connect the two. A chat message does not directly change a workflow stage, and the frontend and API never treat a general conversation as complaint intake or a lifecycle workflow.
-   Operational queries use application query services and authorization-filtered results. They never start or resume a lifecycle graph just because someone asks for a report. Mutations go through deterministic use cases with audit, idempotency, concurrency controls, and outbox events where applicable.

A complaint can therefore have a customer intake conversation, admin review conversations, and technician work conversations, while one workflow run coordinates its lifecycle at a time (Document 06 §5.4).

**Context and access.** Each conversation is linked to its business context (nullable complaint and work-order links, optional asset or context links) and is access-checked for the authenticated participant. Its role and authorization scope are derived by the server from the authenticated actor, never accepted as authoritative input from the client or the model. Conversation history is not shared across roles by default.

## 1.16 Cross-document decision register

These decisions resolve inconsistencies found across Documents 01--12.
If another document disagrees with this register, this register wins and
the other document should be corrected.

| # | Topic | Decision | Detail in |
|---|-------|----------|-----------|
| 1 | Tenancy | Tenant = organization (the service company). Customer accounts belong to one organization; staff join through organization membership. Every operational row carries `organization_id`. RLS is deferred. | 03 §4.0, 04 §6, 11 §5 |
| 2 | Complaint intake | Two ways with one function behind them: the form (`POST /api/v1/complaints`), and the chat, where `create_complaint` prepares a card and the customer's click creates the complaint. The form always stays. The chat becomes the first choice only after the evaluation of Phase 6, Part E (ADR 0010, decision 9). | 02 §2.3, 09 §8.5, §10.4 |
| 3 | Frontend | One responsive React web app (React + Vite + TypeScript, Tailwind CSS, shadcn/ui) for customers, technicians, and admins; mobile-first layouts, installable as a PWA. No native app in the MVP (ADR 0001, replaces the earlier Expo decision). | 10 §3.1 |
| 4 | Async dispatch | Business change plus outbox row in one transaction, then dispatcher, Celery task, graph start/resume. Lifecycle graphs run only in Celery workers; chat agents run in the API process. | 02 §2.18, 06 §9, 08 |
| 5 | Approval ownership | Application use cases are the only writers of approval requests and decisions. `CreateComplaint` creates the review request; workflow nodes verify and load, never re-persist. | 03 §4.7, 06 §5 |
| 6 | Statuses | One lowercase enum per entity, defined in 03 §4.6. No draft state. | 03 §4.6 |
| 7 | Lifecycle | After approval: create work order, investigation, recommendation, assignment approval, execution, completion validation, report, review, finalize. MVP: at most one open work order per complaint. | 06 §3, 03 §4.8 |
| 8 | Persistence and API gaps | Added tables for investigations, recommendations, completion submissions, notifications, knowledge versions, ingestion jobs, task failures. Added `/me`, knowledge-management, and `/operations` endpoints. | 03 §4.12--4.15, 09 |
| 9 | Review decisions | `approve`, `reject` (terminal), `request_changes` (moves to `awaiting_customer_info`; customer reply reopens review as a new version). Assignment rejections are capped, then escalate to manual assignment. | 06 §5, 09 §11 |
| 10 | Conventions | Single complaint graph. Conversation `scope` enum. Permissions use `resource:action` (04 §6). Tool names and SSE events are owned by 09. Repo layout is owned by 02 §2.9. Build order is owned by 12. | 06, 09, 04, 02, 12 |
| 11 | Retrieval | Agentic RAG: agents built with LangChain `create_agent` call retrieval tools on demand, within caps; the backend injects scope and context. Deep-agent harnesses are not used. | 07 §10.6, 09 §15 |
| 12 | RAG components | Use LangChain prebuilt components (loaders, `MarkdownHeaderTextSplitter` + `RecursiveCharacterTextSplitter`, `Embeddings`, `PGVectorStore` with native hybrid search, tool and middleware helpers). Build only the app-specific parts: tenancy/ACL filters, document lifecycle, evidence validation, evaluation. Hybrid search sends only identifiers to the keyword side, builds a new config for every search, and uses a threshold calibrated per embedding model (ADR 0002). **Open until Phase 10:** the PDF loader (PyMuPDF licence), the embedding provider, and the missed exact-identifier target (21 of 22). | 07 §3.1, §9.2, §10.4, §22.1 |
| 13 | Chat integration | The backend (never the model) posts cards into the person's complaint or work-order chat; notification taps deep-link to that chat; admin items appear as live pinned cards; the workflow asks for information through information requests, the chat agent collects answers with a tool, and the outbox resumes the workflow. | 03 §4.4, §4.16, 06 §6.4, 09 §8, §10.5 |
| 14 | Risk-first build | Before Phase 1, throwaway spikes prove the workflow sleep-and-wake loop through the outbox (Spike A) and the retrieval components (Spike B). Gate 0.5 decides go, adjust, or stop. Spike code is not part of the product. **Gate 0.5: adjust, then go** (ADR 0002). Workflow rules from it: await nodes check the database before they interrupt, a database lease is the execution lock, and runs use `durability="sync"`. | ADR 0002, 12 §4 (Phase 0.5), 06 §13, 07 §22.1, 08 §20 |
| 15 | Setup data | Skills, regions, asset types, technicians (skills, regions, work hours, time off), customers, contacts, and assets are created by admins through screens or CSV import (validate, preview, then commit), both calling the same use cases. People get logins by admin invitation only (no public sign-up). Technician eligibility is deterministic backend code; the AI ranks only the eligible set. No agent tool changes setup data. | 03 §4.17, 02 §2.29, 04 §5, 08 §13.1, 09 §26, 10 §6.4, 12 §4 (Phase 4.5) |
| 16 | Close the loop | The lifecycle ends with the customer. After the report is accepted the complaint waits in `awaiting_customer_confirmation`; the customer confirms it is fixed, or it closes automatically after 7 days (setting). The customer can reopen within 14 days (setting); a reopen goes to admin review and starts a new workflow run and a new work order. Customers cancel until work starts and ask to cancel after (admin decides). Duplicates are caught at intake by a deterministic same-asset rule that the backend enforces; admins can mark a duplicate. The workflow run ends at the confirmation request; confirm, close, and reopen are use cases. | 03 §4.18, 02 §2.30, 06 §5.4, §15, 08 §14.3, 09 §27, 10 §6.5, 11 §10.5, 12 §10.2 |
| 17 | LLM trace privacy | LLM traces go to LangSmith cloud (one region, chosen once and recorded). Production traces may carry masked text (names, phones, emails, addresses, IDs, cards, secrets) but only for a sample of conversations; the rest are metadata only. Masking runs in our process, fails closed, and goes through one client factory. Base retention (14 days) only, no auto-upgrade features, no online evaluators or automatic datasets from production, minimal access, and a gate before production tracing starts. Dev and staging use made-up data only. A setting switches production to `metadata_only` or `off` without code changes. | 11 §16.6, 12 §10.3, 02 §2.9, 03 §4.0 |

## 1.17 Summary

FieldOps AI is a modular application in which the frontend communicates
with a FastAPI backend.

The backend owns authentication, business operations, operational
records, and authorization.

AI agents provide interpretation, investigation, recommendations, and
communication through controlled tools.

LangGraph coordinates durable processes involving multiple steps and
human approvals.

Celery executes background tasks.

PostgreSQL stores operational truth; pgvector supports knowledge
retrieval; Redis supports task execution infrastructure.

Notification and file-storage components handle external delivery and
stored artifacts.

**Architectural principle:** A reasoning system may recommend and
request actions, but a controlled software system must validate,
authorize, execute, and record those actions.

This is the foundation on which the remaining architecture documents
will build.
