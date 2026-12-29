# 03 --- Database Design

## 1. Purpose and Scope

This document defines the database design for FieldOps AI: its logical
data model, relationships, persistence boundaries, transaction rules,
and integrity strategy.

Customers report problems through chat. The AI agent gathers details and
calls `create_complaint()` when information is sufficient. Admins
approve or reject complaints, approve technician assignments, and review
completion reports. Technicians perform work and submit
updates/evidence.

PostgreSQL is the operational source of truth. This document does not
finalize API contracts, authentication, agent prompts, LangGraph
internals, or the RAG ingestion pipeline.

## 2. Design Principles

### 2.1 PostgreSQL is authoritative

PostgreSQL owns durable business state: customers, assets, complaints,
approvals, assignments, work progress, evidence metadata, reports, audit
history, idempotency records, and outbox events. Agent memory,
conversation context, Redis, and workflow checkpoints are not
authoritative for business facts.

A complaint exists only after its creation transaction commits. An
approval is valid only after an authorized decision is persisted.

### 2.2 Relational integrity first

Use primary/foreign keys, `NOT NULL`, unique constraints, check
constraints, and indexes for enforceable data integrity. Contextual
business rules belong in application/domain logic, with database
constraints as a final guard where practical.

### 2.3 Transactions stay short

Never hold a database transaction open while calling an LLM, waiting for
a human, retrieving documents, sending notifications, or running a
technician task. Use bounded transactions for writes, commit, and
release resources.

### 2.4 Durable facts versus derived data

Persist business facts and data needed for recovery/audit. Dashboard
counts can be derived or cached. AI summaries are helpful artifacts, but
they do not replace original messages or validated fields. Availability
recommendations are not reservations: eligibility must be rechecked when
assignment is committed.

## 3. Logical Data Domains

These domains can initially share one PostgreSQL instance; logical
separation does not imply microservices or separate databases.

1.  Identity and organization: organizations (tenants), organization
    members, users, customer accounts, account memberships, technician
    profiles.
2.  Assets: customer-owned equipment, location, model, serial
    information.
3.  Conversation: conversations, messages, attachment metadata,
    tool-execution records.
4.  Service operations: complaints, details, status history, work
    orders.
5.  Approvals: approval requests and decisions.
6.  Technician operations: skills, availability, assignments, updates,
    evidence.
7.  Reports: completion report versions and file references.
8.  Workflow runtime: durable run metadata and checkpoint references.
9.  Reliability and audit: idempotency records, outbox events, audit
    events.
10. Knowledge/RAG: document metadata, chunks, embeddings, ingestion
    state.
11. Setup data: catalogs, invitations, CSV imports (§4.17).

## 4. Core Entities

The following is a logical model, not a finalized migration/schema.

### 4.0 Organizations (tenants) and membership

**Tenant = organization**, the service company operating FieldOps AI.

**organizations** - ID (PK), name, status (`active`, `inactive`), `time_zone` (default `UTC`), settings, timestamps. Settings include `llm_tracing` (`on` by default, or `off` for a customer that requires zero retention; Doc 11 §16.6).

**organization_members** - ID (PK), organization ID (FK), user ID (FK),
role (`admin`, `technician`), status (`invited`, `active`, `inactive`), version, timestamps. Unique on
(organization ID, user ID). A user may hold memberships in several
organizations; the active organization is selected per session and
validated server-side (Docs 04 §6, 10 §6).

Customer users belong to an organization through
`customer_account_members` and their customer account.

**Tenant rules.** Every operational table carries `organization_id`
(complaints, work orders, assets, conversations, approval requests,
outbox events, audit events, idempotency records, notifications).
Human-readable references are unique per organization. Knowledge
documents belong to one organization too; there are none for the whole
platform (ADR 0014, decision 35). The only tables without the column are
`organizations` and `users`, because one person can belong to several
organizations. Foreign keys between tenant tables include `organization_id`,
so the database itself refuses a link between two organizations (ADR 0004).
Row-level security is deferred, but the column and
application-layer filtering are mandatory from the first migration.

### 4.1 Users and Customers

**users** - ID (PK) - `clerk_user_id` (unique, stable Clerk subject; Doc 04 §5; nullable until first sign-in, §4.17) - display
name and contact fields, subject to privacy controls - active/disabled
status - timestamps

**customer_accounts** - ID (PK), organization ID (FK, required), account reference, profile metadata, status, timestamps (setup fields: §4.17)

**customer_account_members** - customer-account ID (FK) - user ID (FK) -
membership metadata - unique constraint on account/user

One account may have multiple authorized users. Keep account ownership
and initiating user identity where business/audit needs both.

### 4.2 Technician Profiles and Skills

**technician_profiles** - ID (PK), organization ID (FK), user ID (FK; unique per organization) -
employee/contractor reference if applicable - operational status,
region/assignment metadata, timestamps

**skill_catalog** and **technician_skills** - normalized skill
definitions - technician-to-skill relationship -
qualification/proficiency and validity dates, if needed

**Availability** is stored in `technician_work_hours` and
`technician_time_off` (§4.17).

Availability may be derived from schedules, leave, and active work.
Assignment must re-check current availability; an old AI recommendation
does not reserve a technician.

### 4.3 Assets

**assets** - ID (PK), organization ID (FK), customer account ID (FK) - asset type/category,
manufacturer, model, serial number - location/installation metadata,
operational metadata, timestamps (setup fields: §4.17)

Serial-number uniqueness must be scoped according to real business rules
and data quality. A complaint may have a nullable asset reference if
intake is allowed before the asset is identified. Never let the model
invent an asset ID.

### 4.4 Conversations and Messages

**conversations** - ID, organization ID (FK, required; tenant scope), `scope` (enum: `general`, `complaint`, `work_order`, `knowledge`), optional `purpose` UX tag (`intake`, `support`, `review`, `assignment_review`, `technician_work`), `role_context` (the role and agent configuration, selected by the server; the client and the model never assign the authorization role), customer account (nullable), `created_by_user_id`, channel, status (`active`, `closed`), optional title (only a name that the person gave; the automatic one is made when it is read), version, `last_activity_at` (the last message; it orders the list, and a new message does not raise the version), `agent_thread_id` (the key of the agent's own memory, made by the server and never shown), timestamps, and optional links: `linked_complaint_id`, `linked_work_order_id`, `linked_asset_id` (nullable FKs; the asset link gives knowledge and troubleshooting context)

**messages** - ID, conversation ID (FK), `message_type` (`user`,
`assistant`, `card`), sender type/identity, content or structured
content, sequence/order, timestamp. An answer also has its `run_id` and the
`outcome` of that run (`completed`, `cancelled`, `failed`, `interrupted`). A
`card` message (migration 0017) also has `card_type` (`information_request`,
`status_update`, or, since migration 0019, `confirmation`) and exactly one link
to what it shows: `information_request_id`, `status_history_id` (one change of
the complaint's status), `approval_request_id` (only the customer's request to
cancel), or `prepared_action_id` (what the assistant has prepared).
These are real foreign keys with the organization in them. The API shows them
as a type and an ID. Each link is unique in a conversation, so nothing is
shown twice.

Cards are created only by the backend, never by the model, and have no
sender. Only the title is saved, in `content`, and it holds nothing that a
reader may not see. There is no copy of the rest: text, status, and allowed
actions are read from the linked row each time, with the rights of the person
who reads. So an old card cannot offer a stale action, and a technician who
lost a job no longer sees what was asked.

**Which chats get a card.** Only active ones that exist; a card never creates
a conversation. A question to a customer and a status card go into the chat
about that complaint of each person of the account who has one. A question to
a technician goes only into the chat of the one who was asked. When a person
opens the conversation about a complaint or a job for the first time, the
questions that are still open are added. A conversation from before migration
0017 gets only what comes later.

**Pinned items.** Work addressed to a role rather than a known user
(for example an admin approval request) is not copied into every admin's
chat. When an admin opens the complaint chat, the API adds a live pinned
card for each pending item that admin can act on, computed at read time
(Doc 09 §8.3). It is never saved, so `approval_request` and
`assignment_review` are no values of the column `card_type`.

**Resolution rule.** For `complaint` and `work_order`
scopes, there is at most one active conversation per (actor, role, scope,
linked entity), enforced by partial unique indexes (migration 0015). A person
with two roles has one for each (ADR 0009). `general` scope can
have any number of conversations. Intake starts a new, unlinked
conversation. When the customer confirms the card of a new problem, the
complaint and its link to the conversation are saved in one transaction
(set once, immutable): `conversations.linked_complaint_id` and
`complaints.conversation_id`. The conversation also gets the customer account
of the complaint, so only members of this account see it from then on. One conversation links to at most one
complaint: a new problem starts a new intake conversation. This is what
lets the customer resume the same conversation after submitting.

**Linkage rules.**

-   A conversation does not require a complaint or work-order link. General role conversations are first-class records. Use constraints to enforce sensible linkage (for example, work-order scope requires a work-order link once one is created; general scope does not).
-   Do not rely on a single `customer_account_id` to represent ownership. Admin and technician conversations have different ownership and access rules. Purpose, participants, and links may be normalized into separate tables if needed.
-   A conversation may start general and gain an entity link later, only through an explicit, validated application operation. Prefer a separate focused conversation when switching context materially changes authorization, purpose, or sensitive context.
-   Conversation histories stay distinct. Linking conversations to the same complaint does not mean every participant can read every other conversation. Authorization checks the actor, the role, the linked entity, and the conversation's visibility.
-   A complaint can have several conversations over time (customer intake, admin review, technician work, and later customer support). Its lifecycle stays in the complaint's operational records and its workflow runs (one per run, Doc 06 §5.4). Work-order conversations link to the work order and complaint as appropriate.
-   Conversation history, agent checkpoints, and workflow checkpoints are distinct persistence concerns. A general conversation's agent state is not the complaint lifecycle graph's state.
-   Do not store operational query results as authoritative snapshots in conversation records. Messages may summarize results, but the source data stays in the business tables.

Persist original messages and support pagination. Store uploaded files
in object storage; keep metadata and access-controlled references in
PostgreSQL.

**agent_runs** (migration 0016) - ID, organization ID, conversation ID, `user_message_id` (what is answered), `answer_message_id` (the ID that the answer gets; unique), `created_by_user_id`, `responder` (who answers), `status` (`queued`, `running`, `completed`, `cancelled`, `failed`, `interrupted`), `error_code`, `event_count`, `heartbeat_at`, start and end times, `events_deleted_at`, request ID; since migration 0018 `model`, `prompt_version`, `model_calls`, `input_tokens`, and `output_tokens`

One try to answer one message. It is not a workflow run (§4.6). A partial unique index allows one active run per conversation. The process that answers renews `heartbeat_at` every 5 seconds. After 30 seconds without it any other process marks the run `interrupted`. Whoever changes a run locks the conversation first and then the run. The tokens are those that the provider has counted, only of calls that have ended. The limits for one day (Doc 11 §14.3) are sums of them.

**agent_run_events** (migration 0016; `sources` since 0031) - ID, organization ID, run ID, `sequence` (unique in the run; the ID of the event in the stream), `event_type` (Doc 09 §9), payload

The sources of an answer are kept with the message, in `structured_content`: title, version, pages, and the IDs of the document and its version, as they were. Whether a source still counts is read from the documents each time and is not saved.

The stream reads this table. A partial unique index allows only one last event. The answer in `messages` is put together from these events when the run ends, in the same transaction, so the history is what the stream has shown. The events are deleted 24 hours after the end of the run, and the messages stay.

**tool_executions** (migration 0016) - ID, organization ID, run ID, tool name, checked arguments (only IDs and filters; what a person wrote, such as a reason or a note, is left out), `status` (`running`, `succeeded`, `failed`, `cancelled`), error code, timestamps - no results, no secrets, and no personal data

**prepared_actions** (migrations 0019, 0020, 0025, 0026 and 0028) - ID, organization ID, conversation ID, `run_id` (the answer that prepared it), `kind` (`cancel_complaint`, `reopen_complaint`, `answer_question`, `create_complaint`, and for admins `decide_review`, `release_assignment`, `change_complaint`, and for technicians `report_blocker`, `add_files`, `submit_completion`), complaint ID (empty for a new problem until it is confirmed), `information_request_id` (only for an answer), `asset_id` (the equipment of a new problem, or the new equipment of a change; can be empty), `follow_up_of_complaint_id` (only for a new problem, and can be empty), `approval_request_id` (only for `decide_review`: the review that it decides), `technician_profile_id` (only for `decide_review` that assigns somebody: the chosen technician), `assignment_id` (only for `release_assignment`: who has the job), `work_order_id` (only for a technician's card: the job; also for a technician's `answer_question`, and never for a customer's), `content` (the `reason`, the `answers`, the description, symptoms, and severity of a new problem, the `review`, `decision` and `comment` of an admin's decision, or the `changes` of a complaint with the old and the new values, or for a technician the `reason` and `description` of a blocker, the `answers`, or the `report`: exactly what will be saved. A technician's card also has the `basis` from which it was made, and `said`, the sentence about the outcome, ADR 0013), `status` (`open`, `done`, `refused`, `replaced`, `failed`), `result` (only when done: `cancelled`, `cancellation_requested`, `reopened`, `answered`, `completed`, `created`, and for a decision `approved`, `rejected`, `changes_requested`, `released`, `changed`, and for a technician `blocker_reported`, `files_added`, `report_sent`), `error_code` (only when failed), `error_details` (only when a technician could not take the job: the codes of the reasons), `expires_at` (24 hours after it was prepared), `closed_at`, timestamps

What the assistant has prepared and the customer confirms with a button on a card (ADR 0010), or an admin's decision, release, or change that the admin confirms (ADR 0012). It changes nothing by itself. A partial unique index allows one `open` row per conversation; a new one makes the old one `replaced`. The click locks the complaint, then the conversation, and changes both the complaint and this row in one transaction. A new problem has no complaint to lock: preparing and confirming both lock the customer account, the equipment, the earlier complaint (of a follow-up), the conversation, and then the run. Whether an `open` row has expired, or is not possible any more because the complaint has changed, is worked out when it is read, so nothing has to run for it. A conversation about a complaint prepares actions only for this complaint. The click on a decision runs the use case of the review screen in its own transaction, after the locks of the complaint and the conversation; that use case locks the review. A release and a change do the same with the use cases of their screens.

### 4.5 Complaints

**complaints** - ID (PK), organization ID (FK), human-readable reference (unique per organization) - customer account ID, initiating user ID, conversation ID - asset ID (nullable if
permitted) - complaint description/validated summary -
severity (`safety_risk`, `not_working`, `partly_working`, `minor`; reported by the customer, optional, an admin can correct it) - priority (`low`, `normal`, `high`, `urgent`; set by an admin, default `normal`; never derived from the severity) - status (canonical enum, §4.6), `status_changed_at` (when it got its current status; the time of the transaction that added its newest status history row; the admin's lists of complaints that wait too long use it, ADR 0012), created/updated timestamps, `content_deleted_at` (since then its words and files are gone, §12; migration 0040)

**reference_counters** - ID, organization ID, `prefix` (`FO` for complaints, `WO` for work orders), last number used.
Unique on (organization, prefix). The row is locked while a number is taken, so no number is used twice.

A problem is reported with the form (Doc 09 §10.4) or in the chat. There, the
agent calls `create_complaint()`, which only prepares a card, and the click of
the customer creates the complaint (Doc 09 §8.5). Both run the same function. It validates server-derived identity/account context,
required fields, asset ownership, and business policy before inserting.

Do not trust model-provided identity, permissions, or arbitrary
foreign-key IDs.

**complaint_details** (only if warranted) - complaint ID plus structured
fields such as symptoms, observations, environment, and metadata

Keep stable, frequently queried fields relational. JSONB is for
genuinely flexible/versioned metadata, not a replacement for relational
modeling.

### 4.6 Complaint Status History

**complaint_status_history** - ID, complaint ID - previous/new status -
actor type and ID - reason/comment - timestamp and correlation/workflow
reference

Keep lifecycle history rather than relying only on the current status.
Application/domain operations validate allowed transitions; do not
implement the entire workflow in triggers.

#### Canonical status vocabulary

All documents use these lowercase values. There is no draft state: a
complaint exists only after its creation transaction commits.

**Complaint status:** `pending_admin_review`, `awaiting_customer_info`,
`rejected`, `approved`, `investigation_in_progress`,
`pending_assignment_approval`, `assigned`, `in_progress`,
`awaiting_completion_details`, `pending_report_review`,
`awaiting_customer_confirmation`, `completed`, `cancelled`.

**Work-order status:** `created`, `assigned`, `in_progress`,
`awaiting_completion_details`, `pending_report_review`, `completed`,
`cancelled`. After assignment, the complaint status follows its work
order, updated by use cases in the same transaction. One exception:
when the report is accepted, the work order becomes
`completed` and the complaint waits in `awaiting_customer_confirmation`.

**Assignment status:** `proposed`, `pending_approval`, `approved`,
`rejected`, `cancelled`, `active`, `completed`.

**Approval request status:** `pending`, `approved`, `rejected`,
`changes_requested`, `cancelled`, `expired`.

**Information request status:** `open`, `answered`, `closed`,
`cancelled`, `expired`.

`approved` is a short-lived complaint status set by the approval use
case; the workflow then creates the work order and moves the complaint to
`investigation_in_progress`. `rejected`, `completed`, and `cancelled` are
terminal, except that a `completed` complaint can be reopened within the
reopen window (§4.18). Transition guards live in the domain layer (Doc 02
§2.5, §2.30).

#### Transition policy

Every status change goes through one policy in the domain layer (ADR 0006).
Anything that is not in these tables is refused. "Workflow" is the system
actor that runs the lifecycle: a plain stand-in until Phase 7, then the graph (Phase 7, Part B; runs that began on the stand-in finish on it).

**Complaint**

| From | To | Who | Use case |
|---|---|---|---|
| (new) | `pending_admin_review` | Customer | `CreateComplaint` |
| `pending_admin_review` | `approved` | Admin | `ApproveComplaint` |
| `pending_admin_review` (initial review) | `rejected` | Admin | `RejectComplaint` |
| `pending_admin_review` (reopen review) | `completed` | Admin | `RejectComplaint` |
| `pending_admin_review` | `awaiting_customer_info` | Admin | `RequestComplaintChanges` |
| `awaiting_customer_info` | `pending_admin_review` | Customer | `SubmitInformationResponse` |
| `awaiting_customer_info` | `pending_admin_review` | Admin | `CancelInformationRequest` |
| `approved` | `investigation_in_progress` | Workflow | `CreateWorkOrder` |
| `investigation_in_progress` | `pending_assignment_approval` | Workflow | `PrepareAssignmentReview` |
| `pending_assignment_approval` | `assigned` | Admin | `ApproveAssignment` |
| `pending_assignment_approval` | `investigation_in_progress` | Admin | `RejectAssignment` |
| `assigned` | `in_progress` | Technician | `StartWork` |
| `in_progress` | `awaiting_completion_details` | Technician | `SubmitCompletion` (incomplete) |
| `in_progress`, `awaiting_completion_details` | `pending_report_review` | Technician | `SubmitCompletion` (complete) |
| `assigned`, `in_progress`, `awaiting_completion_details` | `investigation_in_progress` | Admin | `ReleaseAssignment` |
| `pending_report_review` (outcome `not_fixed` only) | `investigation_in_progress` | Admin | `ReleaseAssignment` |
| `pending_report_review` | `in_progress` | Admin | `RequestReportChanges` |
| `pending_report_review` (outcome `fixed` only) | `awaiting_customer_confirmation` | Workflow, after `AcceptReport` | `FinalizeWorkOrder` |
| `awaiting_customer_confirmation` | `completed` | Customer | `ConfirmResolution` |
| `awaiting_customer_confirmation` | `completed` | System | `CompleteComplaintByTimeout` |
| `awaiting_customer_confirmation` | `pending_admin_review` | Customer | `ReopenComplaint` |
| `completed` | `pending_admin_review` | Customer, inside the window | `ReopenComplaint` |
| `pending_admin_review`, `awaiting_customer_info`, `approved`, `investigation_in_progress`, `pending_assignment_approval`, `assigned` | `cancelled` | Customer (only before any work has started) or admin | `CancelComplaint`, `MarkComplaintDuplicate` (admin), `DecideCancellation` |
| `in_progress`, `awaiting_completion_details` | `cancelled` | Admin | `CancelComplaint`, `MarkComplaintDuplicate`, `DecideCancellation` |

**Work order**

| From | To | Who | Use case |
|---|---|---|---|
| (new) | `created` | Workflow | `CreateWorkOrder` |
| `created` | `assigned` | Admin | `ApproveAssignment` |
| `assigned` | `in_progress` | Technician | `StartWork` |
| `in_progress` | `awaiting_completion_details` | Technician | `SubmitCompletion` (incomplete) |
| `in_progress`, `awaiting_completion_details` | `pending_report_review` | Technician | `SubmitCompletion` (complete) |
| `assigned`, `in_progress`, `awaiting_completion_details`, `pending_report_review` (`not_fixed` only) | `created` | Admin | `ReleaseAssignment` |
| `pending_report_review` | `in_progress` | Admin | `RequestReportChanges` |
| `pending_report_review` (`fixed` only) | `completed` | Workflow | `FinalizeWorkOrder` |
| `created`, `assigned`, `in_progress`, `awaiting_completion_details` | `cancelled` | As for the complaint | As for the complaint |

**Assignment**

| From | To | Who | Use case |
|---|---|---|---|
| (new) | `approved` | Admin | `ApproveAssignment` |
| `approved` | `active` | Technician | `StartWork` |
| `active` | `completed` | Workflow | `FinalizeWorkOrder` |
| `approved`, `active` | `cancelled` | Admin | `ReleaseAssignment` |
| `approved`, `active` | `cancelled` | As for the complaint | Cancel use cases |
| (new) | `proposed` | Workflow | Phase 7 |
| `proposed` | `pending_approval`, `cancelled` | Workflow, or as for the complaint | Phase 7 |
| `pending_approval` | `approved`, `rejected`, `cancelled` | Admin, or as for the complaint | Phase 7 |

**Review (approval request)**

| From | To | Who | Use case |
|---|---|---|---|
| (new) | `pending` | Whoever caused it | Create, answer, reopen, prepare assignment, submit completion, ask to cancel |
| `pending` | `approved` | Admin | The approve and accept use cases |
| `pending` | `rejected` | Admin | The reject use cases. Not for reports |
| `pending` | `changes_requested` | Admin | Complaint and report reviews only |
| `pending` | `cancelled` | Customer or admin | Cancel use cases |
| `pending` (report review) | `cancelled` | Admin | `ReleaseAssignment` |
| `pending` (cancellation request) | `cancelled` | Technician | `SubmitCompletion` with outcome `fixed`. The reason is kept for the customer |
| `pending` | `expired` | – | Not used in Phase 3 |

### 4.7 Approval Requests and Decisions

**approval_requests** - ID, organization ID, `approval_type`
(`complaint_review`, `assignment_review`, `report_review`,
`cancellation_request`), complaint ID (always set), work-order ID and
technician-assignment ID (nullable; an assignment review needs its work
order, and has no technician when nobody is eligible), `version`, status (§4.6), requester, assigned approver
(nullable), `reason` (why the requester asks), `closed_reason` (why it was closed without a decision), timestamps. Complaint reviews have a `kind` (`initial`,
`reopen`; §4.18). A report review points to its completion submission (§4.12), and an
approved assignment review to the assignment it created. Only an assignment review has a
`recommendation_id` (the ranked list it shows, §4.12), an `attempt` (which try since the
work order was created or last released), and `manual_selection` (after 3 rejections; then
it cannot be rejected). Generated completion reports moved to Phase 11 (ADR 0011).

**approval_decisions** - ID (the `decision_id` in Docs 06 and 09),
organization ID, approval request ID (unique), outcome (`approved`,
`rejected`, `changes_requested`), deciding user, reason, decision timestamp.
A decision is never edited.

All approval types share these two tables. Subjects are real foreign keys,
not a generic `subject_type/subject_id` pair, which could not be enforced
(ADR 0004).

Decisions must be atomic and concurrency-safe. Only a pending request
can be decided. Persist the decision and corresponding business
transition in one transaction, and write an outbox event in that same
transaction.

**Ownership and re-review.** Approval requests are created by
application use cases (for example `CreateComplaint` creates the
complaint-review request in its own transaction). Workflow nodes only
verify them or idempotently get-or-create them as a safety net, and never
re-persist decisions. A `request_changes` decision sets the request to
`changes_requested` and moves the complaint to `awaiting_customer_info`;
the customer's reply creates a new request version for the same subject. The same transaction creates the `complaint_clarification` information request addressed to the customer, with the admin's comment as its prompt (§4.16).
`organization_id` is required.

**Uniqueness.** A review request is unique per complaint, approval type, and
version, and a request has at most one decision. The database enforces both,
so a duplicate or late decision cannot create a second one (ADR 0002).

### 4.8 Work Orders

A complaint describes the reported problem; a work order represents
authorized work. They should not be conflated if one complaint may lead
to multiple visits or work scopes.

**work_orders** - ID, organization ID (FK), complaint ID, work-order reference (unique per organization) -
status, scope/instructions - scheduled window (if known) -
created/started/completed timestamps

**MVP rule:** at most one *open* work order per complaint, enforced by a
partial unique index on `complaint_id` where status is not `completed` or
`cancelled`. Return visits create a new work order after the previous one
closes. `started_at` is the first start on the work order, and a release does not
clear it (§4.18). Work orders are created by the `CreateWorkOrder` use case, invoked
by the workflow's `create_work_order` node after complaint approval.

### 4.9 Technician Assignments

**technician_assignments** - ID, organization ID, work-order ID,
technician profile ID - status (§4.6) - proposal actor and
rationale/criteria snapshot if audit requires it -
assigned/accepted/started/completed timestamps. The approver, decision time,
and reason are in `approval_decisions` (§4.7).

At most one assignment per work order is `approved` or `active`, enforced by a
partial unique index. Keep assignment history. Reassignment should not erase the previous
technician or decision trail. The AI may recommend; the application
validates eligibility; a human decision is persisted. Rejection should
retain reason and lead to a new proposal or explicit manual selection.

### 4.10 Job Updates and Evidence

**work_order_updates** - ID, organization ID, work-order ID, author user ID - type
(`observation`, `measurement`, `work_performed`, `note`, `part_used`), description, value and unit
(only for a measurement, and kept exactly as sent), observed time, created time. Rows are
only added, while the work order is `in_progress` or `awaiting_completion_details`. They
stay after a release, and the next technician sees them. A part is free text: there is no
parts catalog (ADR 0013).

**work_order_blockers** - ID, organization ID, work-order ID - reason (`part_missing`,
`tool_missing`, `no_access`, `not_safe`, `help_needed`, `other`), description (the
technician's words) - reported-by user, created time - ended time, ended-by user, and how
it ended (`by_technician`, `released`, `reported`, `cancelled`), all empty while it is open.
A partial unique index allows one open blocker per work order. A blocker is not a status of
the work order, and there is no outbox event for it (ADR 0013). It can be reported while the
work order is `assigned`, `in_progress`, or `awaiting_completion_details`. The technician ends
it; a release, a complete report, and a cancellation end it too.

**evidence_items** - ID, organization ID, complaint ID (required),
work-order ID (nullable: customers attach evidence before any work order
exists; required for a technician's file), submitted-by user and the side
they sent it as (`submitted_role`: `customer`, `technician`, `admin`) -
evidence type (`photo`, `document`; `video` is in the type list but never
accepted) - storage key made by the server - file size, content type,
SHA-256 checksum of the original, description, original file name (1 to 200
characters, cleaned) - status (`pending`, `checking`, `available`,
`refused`, `rejected`), why it was refused (`refusal`: `virus`,
`file_missing`, `encrypted`), number and time of its virus scans - what
uses it (`used_for`: `complaint`, `job`, `note`, `answer`, `not_fixed`,
`reopen`, `report`, and `used_by_id`; both empty for a draft) - timestamps.

A file is opened only when it is `available` and used (Doc 11 §9.2). Lists
also show a used PDF that waits for its virus scan (`checking`) or did not
pass (`refused`, its content is deleted; migration 0032, ADR 0015). A draft
is a file for a form that is sent later; the form uses it in its own
transaction. Two indexes serve the limit per hour and person and the cleanup
of unused files (migration 0014, Doc 09 §12.4).

File bytes and previews are kept by the `FileStorage` port (Doc 02 §2.29),
today a private local folder; PostgreSQL holds metadata and the key. Files
are read only through the API after an access check. There is no public or
signed link.

### 4.11 Completion Reports

**completion_reports** - ID, organization ID, complaint ID, work-order ID
(unique) - the technician's report it was made from
(`completion_submission_id`) and the review that accepted it
(`approval_request_id`, which has the reviewer, the time and the comment) -
the version of the rules that made it (`generator`, now `rules-1`) - content
(complaint reference, equipment as it was called then, work performed, parts
used, observations) - which lines the admin hid or added, by their place
(`choices`) - IDs of the technician's files that the customer may open
(`evidence_item_ids`) - created time. Migration 0033.

What the customer reads about a finished job, made with fixed rules and
without a model (ADR 0015). It is saved in the transaction that accepts the
technician's report, and never edited, so there is no version and no review
status. The customer sees it once the work order is `completed`; the date
comes from there. The technician's report stays the full record. Jobs that
were finished before migration 0033 have none.

### 4.12 Workflow-produced artifacts

**investigation_reports** - ID, organization ID, complaint ID, work-order
ID, version, status (`plain`, `completed`, `unavailable`) and, only when
unavailable, its reason (`model_error`, `budget`, `time_limit`,
`call_limit`, `invalid_output`), summary, structured findings (hypotheses,
recommended checks, safety cautions, confidence), source references of the
cited evidence (title, version, pages, document version and chunk IDs), counts of searches and
model calls, input and output tokens, model name, producing workflow run
ID, created at. Unique on (complaint ID, version). Never edited; one per
work order. The agent's messages are not saved.

**technician_recommendations** - ID, organization ID, complaint ID,
work-order ID, investigation report ID, version, ranking version
(`rules-1`), ranked candidates (technician profile ID, rank, reason codes,
eligibility snapshot), counts of failed rules when nobody is eligible,
requirement warnings, feedback from earlier rejections (staff only),
created at. Unique on (complaint ID, version). There are no `proposed`
assignments (ADR 0011): an assignment review references the
recommendation it shows (`approval_requests.recommendation_id`), with its
`attempt` and `manual_selection`.

**completion_submissions** - ID, organization ID, work-order ID, version,
submitted by, `outcome` (`fixed`, or `not_fixed` with a required
explanation), structured content (work performed, parts, observations),
evidence item IDs, validation result (`incomplete`/`complete`), missing
fields, timestamps. Completion reports reference a submission.
Complete means at least one "work performed" entry, at least one
observation, and an outcome; parts are optional. An admin reviews every
complete submission. One with `not_fixed` cannot be accepted: the admin
requests changes or releases the technician (ADR 0006). Only the first
submission after a start or a correction may be incomplete; the technician is then asked
for the missing fields, and from then on an incomplete one is refused with
`MISSING_FIELDS`. A submission is never edited: a correction is a new version.

### 4.13 Notifications

**notifications** - built in Phase 11, Part C (migration 0034, ADR 0015). One
change for one person: ID, organization ID, recipient user ID, `role` (as whom
they hear of it), `type`, `source_id`, `complaint_id`, `work_order_id` and
`approval_request_id` (both only if there is one), `created_at`, `read_at`.

- It has no text. The app makes the words from the type, so they can be translated later.
- `source_id` is the record that it is about: the change of the status, the review, the
  question, the assignment, or the blocker. It is unique together with the person and the
  type, so nobody hears of one thing twice.
- It is written in the transaction of the change, and deleted after 90 days, read or not.

**notification_emails** - built in Phase 11, Part D (migration 0035). The delivery of one
notification by email: ID, organization ID, `notification_id` (unique, and deleted with it),
`status`, `reason`, `send_number`, `requested_at`, `unclear_since`, `sent_at`, `provider_message_id`,
`claimed_by` and `claimed_until`, timestamps.

- `status` is `pending`, `sent` (the provider accepted it), `failed`, or `skipped` (not sent on purpose).
- `reason` is why it was skipped, or the name of the error. Never the text of the provider.
- `unclear_since`: since then it may have been sent without our knowledge. `send_number` counts how often an
  admin asked for a new email. It is a part of the key for the provider (Doc 08 §14.4).
- It has neither the address nor the text. Both are made at the moment of sending.
- The attempts are not counted here, but in the event of the next attempt.

`users.emails_enabled` (default true) is the switch of a person for these emails. `information_requests.reminder_count`
and `last_reminder_at` say whether somebody was reminded of a question.

### 4.14 Knowledge versions and ingestion jobs

Built in Phase 10, Parts B and C (migrations 0029 and 0030). All six have `organization_id`, and it is never empty (ADR 0014, decision 35).

**knowledge_documents** - ID, title, `doc_type` (`manual`, `parts`), `audience`
(`technical` by default, or `customer`), publisher, language (two letters), `version` for
changes by two admins at once, timestamps.

**knowledge_document_models** - ID, document ID, manufacturer, model, both as
text like on an asset. A document without a row counts for all equipment.

**knowledge_doc_versions** - ID, document ID, `number` (1, 2, …), the revision
as the publisher calls it, `status`, `refusal`, file name, storage key,
SHA-256, size, number of pages, who uploaded it, `checked_at`,
`file_deleted_at`, timestamps. Status: `quarantined`, `checked`, `rejected`,
`published`, `superseded`, `revoked` (Doc 07 §5). The database allows only one
published version of a document. `index_job_id` names the job whose chunks
count; without it, a version cannot be published. Also: `chunk_count`, the
numbers of pages that were not read, have no text, or have unreadable signs,
who published and revoked it and when, `superseded_at`, and `revoke_reason`. The
same file is only once in an organization, except for rejected versions, and
revoked ones whose file was deleted.

**ingestion_jobs** - One check or one preparation of one version: ID, document
version ID, `kind` (`check`, `prepare`), `status` (`queued`, `processing`,
`succeeded`, `failed`), `stage` (`virus_scan`, `reading`; `extracting`,
`embedding`), `done` and `total` (pages or chunks of the stage), `problem`,
attempts without progress, the claim of a worker, `ended_at`, timestamps. Only
one is open for a version at a time. Its ID is the `operation_id` of Doc 09
§14.2.

**knowledge_pages** - The text of one page as it was read: version ID, `number`,
`text` (Markdown), `problem` (`not_read`, `no_text`, `unreadable_signs`). Unique
for version and number. A worker goes on from here after a crash, and an admin
reads it before publishing.

**knowledge_chunks** - Version ID, the job that made it, `position`, `text`,
`context` (the line that is embedded before the text), section, first and last
page, `kind` (`text`, `table`, `procedure`, `warning`, `diagram`, `contents`),
`content_hash` (SHA-256 of what is embedded), `embedding_model`, `embedding`
(`vector(384)`, empty until it is made), and `content_tsv`, a generated
full-text column (Doc 07 §9.3). Unique for job and position, so a repeated step
makes no duplicates.

Status, audience, language and equipment are **not** copied into the chunks. A
search joins the version and the document, so a change of them counts at once.
A chunk can be found only if its version is `published` and `index_job_id` is
its job. This is one row, so a switch from old to new chunks is one update.
There is no table of a record manager (ADR 0014, decision 37).

### 4.15 Task failures

Built in Phase 7, Part A (migration 0021, ADR 0011). Before, a failed task was
only in the logs, and its result on the record itself (ADR 0008).

**task_failures** - ID, organization ID (nullable), task name, safe
payload reference (IDs only), error class, attempts, first/last failure
timestamps, resolution status (Doc 08 §17).

As built: `failure_key` (the task name and the reference) has a partial unique
index on the open rows, so a repeat counts up `attempts`. The status is `open`,
`resolved`, or `ignored`, and `resolved_at` is set exactly when it is not
`open`. It is not a tenant table, because a failure may belong to no
organization. Since Part D, the `workflows` commands show the rows and
resolve or ignore them (Doc 06 §15). A regular job has an empty reference, so it has one
open row, however often it fails, and its next good run resolves it (ADR 0016).

**api_minutes** (migration 0045, ADR 0016) - `minute` and `process` (PK together; a process of the
API makes its ID at its start), `seen_at`, `requests`, `failed`, `slow`. Each process adds its numbers
every ten seconds. The alerts about the API read them. Not a tenant table.

**background_signs** (migration 0037, ADR 0016) - `name` (PK: `dispatcher`, `beat`,
`scanner`, `queue:<name>`, or `job:<task name>`), `seen_at`, `value` (only of the
scanner: how many days old its signatures are). When something in the background was last
seen at work, or a regular job had its last good run. One row each, for the whole server,
so it is not a tenant table. For the backups it has four more: `backup` (`seen_at` is how old the
data in the newest good one is, and not when it was made), `backup:failed` (`value` is the
reason, gone after a good one), `backup:tried` (when one was restored as a test), and `files`
(how many files are lost).

**restores** (migration 0038, ADR 0016) - `backup` (its name), `data_until`, `restored_at`, and
`released_at`. One row for each time that the database was brought back from a backup. As long as
`released_at` is empty, nobody sends emails and invitations by themselves. Not a tenant table.

### 4.16 Information requests

When the workflow or an admin needs information from a person, the need
is stored as a request. The person answers in their chat (or a form), and
the answer is stored as a response.

**information_requests** - ID, organization ID, complaint ID, work-order
ID (nullable), `kind` (`complaint_clarification`, `completion_details`,
`report_correction`, `resolution_confirmation`), addressee (user ID and role: customer or
technician), requested by (admin user ID or system/workflow run), source
(`review_changes_requested`, `completion_validation`,
`report_review_changes_requested`, `report_accepted`), source reference (a real foreign key: exactly one of approval request ID
and completion submission ID), prompt text, field specs (JSON list of key,
label, type, required, hint), status (§4.6), version, optional due date,
reminder count and last reminder time, timestamps.
Unique on (source reference, version), and at most one open request per
complaint and kind. Repeated calls are recognized by `idempotency_records`.

**information_responses** - ID, request ID, request version, submitted
by, submitted via (`chat_tool` or `form`), answers (JSON validated against
the field specs), evidence item IDs, validation result, idempotency key,
timestamps. Responses are never edited; a resubmission is a new response.

**Rules.** Requests are created only by application use cases: the
review-decision use case for `request_changes`, and
`CreateInformationRequest` (invoked by workflow nodes, idempotent) for
workflow-originated requests. Status changes only through use cases:
`answered` when a valid response is accepted, `closed` when the workflow
consumes it or when the technician sends a report without using the question, `cancelled`
by an admin or by a release. Cancelling a question to the technician changes no other
status, and a `resolution_confirmation` cannot be cancelled. Answers to completion requests
produce a new `completion_submissions` version; answers to complaint
clarifications attach to the complaint and open a new review version.
`organization_id` is required. Creating a request also posts the matching
`information_request` card to the addressee's resolved conversation for
that complaint or work order, in the same transaction.

### 4.17 Setup data

Setup data is what must exist before technician ranking can work: skills, technicians, customers, and assets. Admins create it through screens or CSV import (Doc 09 §26, Doc 10 §6.4). Both paths call the same use cases (Doc 02 §2.29). AI agents never create or edit setup data (MVP). Every table below carries `organization_id`, and every change is audited (§12).

**Catalogs (per organization).** Short lists that other records point to. Each has a stable `code` (unique per organization) that CSV files use. Entries are deactivated, never deleted, once referenced.

- **skill_catalog** - ID, organization ID, `code`, name, description, active, timestamps.
- **service_regions** - ID, organization ID, `code`, name, active. A region is a named service area, not a map. Distance routing is deferred.
- **asset_types** - ID, organization ID, `code`, name, active.
- **asset_type_skills** - asset type ID, skill ID, `requirement` (`required` or `preferred`). Unique on (asset type, skill). This is the link from an asset to the skills a job needs.

**Technicians.**

- **technician_profiles** (extends §4.2) - adds `employee_ref` (unique per organization), `time_zone` (default: the organization's), `max_active_jobs` (null = use the organization default in `organizations.settings`; no value anywhere = no cap), `status` (`active`, `inactive`). Login state lives on `users`.
- **technician_skills** - technician ID, skill ID, `proficiency` (`basic`, `qualified`, `expert`), `valid_until` (nullable; an expired skill does not count), timestamps. Unique on (technician, skill).
- **technician_regions** - technician ID, region ID.
- **technician_work_hours** - technician ID, `weekday` (1 = Monday to 7 = Sunday), `start_time`, `end_time` (local time in the technician's time zone). A day may have several rows (split shifts); rows must not overlap. An `end_time` of `00:00` is midnight at the end of the day, so a night shift is two rows. The eligibility rules join rows that touch.
- **technician_time_off** - ID, technician ID, `starts_at`, `ends_at`, `kind` (`leave`, `sick`, `training`, `other`), note (never shown to customers), `source` (`admin` or `technician`), created by (null for a command), `cancelled_at`, timestamps. Entries are cancelled, never deleted.
- Workload is derived, not stored: the technician's assignments in `approved` or `active` status (§4.6). `pending_approval` does not reserve anyone.

**Assets and customers.**

- **assets** (extends §4.3) - adds `asset_type_id` (required) and `service_region_id` (nullable), both created in Doc 12 Phase 3 together with the tables they point to, `external_ref` (the customer's or ERP tag; unique per organization when present; required for CSV rows), `status` (`active`, `retired`), site address and notes. Assets from before the rule have the type `UNSPECIFIED`. A retired asset cannot be chosen for a new complaint. A duplicate manufacturer plus serial number within an organization is a warning, not an error. An asset belongs to exactly one customer account.
- **customer_accounts** (extends §4.1) - adds `account_ref` (unique per organization), `name`, contact email and phone, address, `status` (`active`, `inactive`). An inactive account cannot create complaints.
- **customer_account_members** - adds `version`. The people are `users` rows created through invitations.

**Users and invitations.**

- **users** (extends §4.1) - `clerk_user_id` is nullable until the person's first sign-in. Adds normalized `email` (unique) and `status` (`invited`, `active`, `disabled`). An invited person exists as a `users` row, with a technician profile or account membership, before they ever sign in.
- **user_invitations** - ID, organization ID, normalized email, `role` (`admin`, `technician`, `customer`), target (technician profile ID, or customer account ID for `customer`), user ID, `clerk_invitation_id`, `status` (`pending_send`, `sent`, `accepted`, `expired`, `revoked`, `failed`), invited by, sent, expires, and accepted timestamps, last error class, resend count, and `claimed_by` with `claimed_until`: only one worker at a time sends an invitation, and it may save the result only while it holds this claim (Doc 08 §14.2). Only one open invitation (`pending_send` or `sent`) per organization, email, role, and target. This rule replaces an idempotency key (ADR 0005). How an invitation is claimed is in Doc 04 §5.

**CSV imports.**

- **import_jobs** - ID, organization ID, `type` (`skills`, `regions`, `asset_types`, `technicians`, `customers`, `contacts`, `assets`), `status` (`uploaded`, `validating`, `validated`, `committing`, `completed`, `completed_with_errors`, `failed`, `cancelled`, `expired`), original file name, storage key, SHA-256 hash, size, counts (total, create, update, unchanged, warning, error, applied), created by, committed by, the times of validation, expiry, commit, end, and purge, `problem` (`not_an_admin`, `file_missing`, `gave_up`, `unexpected`; only on a failed import), `claimed_by` with `claimed_until` (only one worker at a time has it), `attempts` since the last progress, version, timestamps. A partial unique index allows one `committing` import per organization and type. The idempotency key is in `idempotency_records`, like for every other `POST`.
- **import_rows** - job ID, row number, natural key, `action` (`create`, `update`, `unchanged`, `error`), warnings and errors (JSON lists of code, column, message), raw values (JSON), `target_state` (how the record was at the check), applied timestamp, resulting record ID. Unique on (job, row number). `applied_at` is saved in the same transaction as the change, so no row is applied twice. The rows are deleted under the retention rule in Doc 11 §17.2, because a natural key can be an email address.
- **Natural keys** make re-uploads safe: `code` for catalogs, `employee_ref` for technicians, `account_ref` for customers, contact `email` within an account, and `external_ref` for assets.

**Work-order requirements.**

- **work_order_required_skills** - work order ID, skill ID, `requirement` (`required` or `preferred`). `CreateWorkOrder` copies the asset type's skills at creation. An admin may edit them until the assignment is approved (Doc 09 §26.9). With no asset type and no edits, there is no skill filter, and the recommendation says so.

**Eligibility** is derived at query time, never stored. The rules are in Doc 02 §2.29. An old recommendation does not reserve a technician, so eligibility is checked again when an assignment is committed (§9).

### 4.18 Closing the loop: confirm, reopen, cancel, duplicates

A complaint is finished when the customer says it is fixed, or after a quiet period. The customer can also cancel and reopen. The same problem reported twice is caught at intake. Use cases: Doc 02 §2.30. APIs: Doc 09 §27. Screens: Doc 10 §6.5.

**New complaint fields** (extends §4.5):

- `completed_at`, `closed_by` (`customer`, `system_timeout`, `admin`). `admin` means that an admin rejected a "not fixed" of a complaint that was never completed before. It cannot be reopened, only followed up.
- `reopen_count`, `last_reopened_at`.
- `cancelled_at`, `cancelled_by_user_id`, `cancel_reason_code` (`customer_request`, `duplicate`, `admin_decision`), `cancel_reason_text`.
- `related_complaint_id` (nullable) and `relation_kind` (`follow_up` or `duplicate_of`). A follow-up is a new complaint linked to an earlier completed one. `duplicate_of` is set when a complaint is cancelled as a duplicate of another. A complaint has one link: if it was a follow-up, the audit event keeps the earlier link.

**complaint_notes** - ID, organization ID, complaint ID, author user ID and role, body, evidence item IDs, created at. Notes are never edited. Customers add them to give more details to a complaint that is already open. Admins and the assigned technician can read them. Notes are untrusted text (Doc 11 §10.5).

**Workflow runs** (§8): `workflow_runs` carries `run_number` and `run_kind` (`initial`, `reopen`). A complaint has one run for its first pass and a new run for each reopen. Unique on (complaint, run number). The number is `reopen_count + 1`. A run ends when the work order is finished or the complaint is rejected (`completed`), or when the complaint is cancelled (`cancelled`).

**Information request kind** (§4.16): `resolution_confirmation`, source `report_accepted`, addressed to the customer who reported the complaint. Field specs: `outcome` (`fixed` or `not_fixed`, required), `comment` (required when `not_fixed`), optional evidence. Its due date is the creation time plus `confirmation_days`. This is the only kind that expires (status `expired`). Other kinds never expire in the MVP.

**Approval types** (§4.7): complaint reviews have a `kind` (`initial` or `reopen`). New type `cancellation_request`: a customer's request to cancel after work has started, decided by an admin.

**Organization settings** (`organizations.settings`): `confirmation_days` (default 7), `confirmation_reminder_days` (default 3; one reminder), `reopen_window_days` (default 14). Defaults are suggestions that admins can change later.

**The path after the work is done.**

```text
pending_report_review
  ↓ report accepted (work order becomes completed)
awaiting_customer_confirmation   (customer asked "Is it fixed?")
  ├─ customer says fixed ─────────────→ completed (closed_by = customer)
  ├─ no answer in confirmation_days ──→ completed (closed_by = system_timeout)
  └─ customer says not fixed ─────────→ pending_admin_review (reopen review)

completed ── customer reopens within reopen_window_days ─→ pending_admin_review (reopen review)
```

An admin approving a reopen review creates a new work order and starts a new workflow run. An admin rejecting it returns the complaint to `completed`: the earlier outcome stands, the customer is told why, and the reopen window is not extended. After the window, the customer starts a new complaint linked to the old one (`relation_kind = follow_up`).

**Who can cancel, reopen, or add notes.**

| Complaint status | Customer | Admin |
|---|---|---|
| `pending_admin_review`, `awaiting_customer_info`, `approved`, `investigation_in_progress`, `pending_assignment_approval`, `assigned` | Cancel. Ask to cancel if a technician has already started on the open work order (after a release) | Cancel, mark as duplicate |
| `in_progress`, `awaiting_completion_details` | Ask to cancel (an admin decides) | Cancel, mark as duplicate |
| `pending_report_review`, `awaiting_customer_confirmation` | Confirm or say not fixed (at `awaiting_customer_confirmation`) | None here. Releasing the technician after a `not_fixed` report is in §4.6 |
| `completed` | Reopen within the window | None |
| `rejected`, `cancelled` | None | None |

Customers can add notes while the complaint is in any status from `pending_admin_review` to `awaiting_customer_confirmation`. Any member of the customer account may act, because the work belongs to the account. Every action is audited.

**Cancelling** (one transaction): the complaint becomes `cancelled`; its open work order becomes `cancelled`; its open assignment (`proposed`, `pending_approval`, `approved`, or `active`) becomes `cancelled`; pending approval requests and open information requests become `cancelled`; a status-history row, an audit event, and a `ComplaintCancelled` outbox event are written. History is kept and nothing is deleted.

**Reopening** (one transaction): the complaint becomes `pending_admin_review`; `reopen_count` goes up by one; any open `resolution_confirmation` request becomes `answered` with outcome `not_fixed`; a new complaint-review approval request with `kind = reopen` is created, carrying the customer's reason and evidence and pointing to the earlier work order and report; a `ComplaintReopened` outbox event starts the next workflow run. The earlier work order stays `completed`, so the one-open-work-order rule (§4.8) still holds.

**Possible duplicate rule** (deterministic, no AI): another complaint in the same customer account with the same asset that is open, is in `awaiting_customer_confirmation`, or was completed within the reopen window. Complaints that were `rejected` or `cancelled` never match. If the new complaint has no asset, no automatic check runs. A follow-up never matches the complaint that it follows up, because that link already says how they belong together; it is still compared with all others. Admins can still mark a duplicate by hand. A duplicate marked by an admin must be in the same customer account as the original, and the original must not itself be cancelled.

### 4.19 Keeping and deleting

Built in Phase 12, Part G (migration 0040, ADR 0016).

**audit_reasons** - ID (the one of the audit entry; no foreign key), organization ID, `text`, created at. What a person
typed as the reason of an entry. The entry itself has only our own codes, because nobody can delete it for 36 months.

**erasures** - ID, organization ID, `kind` (`person`, `customer`), `record_id`, `requested_at`, `finished_at` (everything of
ours is gone), `clerk_user_id` and `clerk_invitation_ids` (what is still to be deleted at Clerk; empty afterwards),
`provider_done_at`. Who has asked for the deletion of their data. The same is written down next to the backups first.

**retention_switch** - one row for the whole server: `is_on`, `changed_at`, `looked_at` (the last run), `stopped` (why nothing
is deleted at the moment). **retention_days** - `kind` and `day` (PK), `due` (the largest number of the day), `deleted`,
`is_fine` (false: much more than usual, and nobody has said yes to it). Kept for 30 days. Neither is a tenant table.

## 5. Relationships

-   Organization 1 → many members, customer accounts, technician
    profiles, assets, conversations, complaints, work orders, and
    organization-owned knowledge documents.
-   Customer account (belongs to one organization) 1 → many account
    members, assets, conversations, complaints.
-   Conversation 1 → many messages.
-   Complaint belongs to a customer account and initiating user; may
    reference an asset and conversation.
-   Complaint 1 → many status-history entries and approval records.
-   Complaint 1 → many work orders over time, at most one open at a time (MVP rule, §4.8).
-   Work order 1 → many assignment records over time, updates, evidence
    items, report versions.

Avoid cascade deletion of operational history. Use deactivation/soft
deletion for identities where appropriate and controlled retention for
conversations/files.

## 6. Complaint Creation: Transaction and Idempotency

The form and the click on a card in the chat run the same function
(`report_problem`).

It: 1. derives authenticated customer, account, and organization context from the server; 2. validates structured complaint input; 3. checks asset
existence/ownership if referenced; 4. applies business rules; 5. inserts
complaint and initial status-history record; 6. creates its approval
request; 7. inserts an outbox event for notifications/workflow
continuation; 8. commits; 9. returns the confirmed complaint
ID/reference and status to the tool and agent.

Steps 5--7 should share a transaction when all writes are in PostgreSQL.
The agent must not tell the customer that creation succeeded until it
receives the confirmed result.

### Idempotency

Retries can occur due to timeouts, runtime retries, or duplicate events.
Use an idempotency key scoped to organization, actor, and operation, store its
request fingerprint and resulting resource ID. Same key/same payload
returns the existing result; same key/different payload is rejected.

Do not use semantic similarity as the idempotency mechanism. Similar
reports can be legitimate. Similarity-based duplicate detection may be a
separate advisory feature.

A record is deleted after 30 days. One of a workflow stays until its run has ended: a run can wait for a person for months,
and then does its last step again. One of something that the assistant has saved from a chat stays as long as the chat
(ADR 0016).

## 7. Transactional Outbox

For a committed business change that must trigger a notification, Celery
task, workflow resume, or external integration, write an outbox row in
the same transaction. A dispatcher publishes/processes committed events
and records delivery attempts.

At-least-once delivery is expected; consumers must be idempotent. The
outbox makes the intent durable but does not guarantee exactly-once
external delivery.

**outbox_events** - event ID (PK), organization ID, event type, aggregate
type and ID, small versioned payload (IDs only), status (`pending`,
`dispatched`, `failed`), attempt count, `available_at` (when the dispatcher looks at it next;
each try moves it), `due_at` (when it should have been sent; it never moves, so an old event is
seen as old; migration 0037), `claimed_by`,
`claimed_until`, `dispatched_at`, last error, correlation ID, created at. A partial index on
`dispatched_at` (migration 0039) finds events that were sent and never handled (Doc 08 §15). The
claim columns let several dispatchers work safely and let a crashed
dispatcher's claim expire (Doc 08 §6.3).

**event_receipts** - ID, organization ID, event ID, consumer (the name of
the worker task, later for example a workflow run), created at. Unique for an
event and its consumer. A consumer saves it in the same transaction as the
result of its work, and skips an event that already has one. There is no
link to `outbox_events` (ADR 0008). An event is deleted 30 days after it was sent, together with its
receipts in one transaction. An event of the workflow without a receipt stays while its complaint is
open, because somebody may have to send it again.

Examples: complaint awaiting approval, decision recorded, assignment
proposed/decided, technician update submitted, report ready for review,
customer notification required.

## 8. Workflow Persistence

LangGraph state/checkpoints represent execution progress, not business
truth. Persist durable metadata connecting a workflow run to the
relevant complaint/work order/approval: - run ID and business-record
reference - current stage/wait reason if useful operationally -
checkpoint reference/backend - status, timestamps, terminal error
metadata

**workflow_runs** - ID (PK; also the LangGraph `thread_id` and the
`workflow_id` used in Docs 06 and 08), organization ID, complaint ID,
`run_number`, `run_kind` (§4.18), `graph_version` (the graph version the run
started with, Doc 06 §14), execution status (Doc 06 §7), current stage, last error code,
started, finished, created, and updated timestamps. A partial index on the execution status and
the update time holds only runs that have not ended well, for the reconciler and the state of the
background work (migration 0037).

**workflow_leases** - workflow run ID (PK), organization ID, owner, fencing
token (plus one on each takeover), `lease_until`. One row per run; only the
worker holding the lease may advance the graph (Doc 06 §13). Added in Doc 12
Phase 7.

As built (migration 0021, ADR 0011): the lease also has `heartbeat_at`, and
`owner` and `lease_until` are both set or both empty (released). The token
is above zero. `workflow_runs` gets `waiting_for` (the `wake_key` it waits for)
and `recover_count`. A use case that the workflow calls with a fence locks the
complaint first, and then reads the lease row with `FOR SHARE`; a takeover
waits until that write is committed.

Migration 0023 (Phase 7, Part D) adds `workflow_runs.checkpoints_deleted_at`,
set by the hourly job that deletes the checkpoints of runs completed or
cancelled 30 days ago (partial index on `finished_at` for those still to do),
and gives failed runs without `finished_at` their last change. `recover_count`
counts the reconciler's tries since the run last made progress.

Decision: the LangGraph checkpointer is PostgreSQL-backed, in a dedicated schema (Doc 06 §8). Domain tables and checkpoint records keep separate responsibilities.

For human waits, persist the approval and business status, checkpoint
the workflow, release worker/request resources, then resume on a durable
decision event. Revalidate business state and authorization when
resuming. Do not hold transactions or Celery workers open during
approval waits.

## 9. Concurrency and Consistency

### Approval races

Guard decision updates with current status = pending; verify affected
row count. If already decided, return a conflict or idempotent prior
result, never silently overwrite.

### Optimistic concurrency

Use a version field or expected-current-state condition for records that
can be edited concurrently. Detect stale updates.

### Assignment races

Re-check workload and availability when committing assignment. Where
capacity limits are strict, enforce through appropriate constraints,
locking, or transactional allocation. Recommendation-time checks are not
reservations.

### Cancellation and reopen races

Cancel, reopen, confirm, notes, and the technician's start-work action all
lock the complaint row and check its current status. If a customer taps
Cancel while the complaint is `assigned` and the technician starts work
first, the cancel use case sees `in_progress` and turns the action into a
cancellation request for an admin. The result tells the customer which
one happened. A confirmation answer and the automatic close can race;
whichever commits first wins, and the other sees a non-matching status and
changes nothing.

### Workflow retries

Use stable operation IDs and idempotent application use cases. Retry
should re-read state and safely continue, not repeat non-idempotent side
effects.

## 10. Indexing

Add indexes based on query patterns and confirm them with query plans.
Likely initial indexes: - primary keys and unique complaint reference; -
complaints by account + created time; - complaints by status + created
time (admin queue); - complaints by status + `status_changed_at` (waiting too long, ADR 0012); - messages by conversation + sequence/time; -
conversations by person + last activity; -
approval requests by status + created time and approver + status; - work
orders by complaint + status; - assignments by technician + status and
work-order ID; - evidence by work-order + created time; - outbox by
delivery status + created time; - idempotency key unique within scope.

**A list asks the database once, and not again for each row** (ADR 0016). `test_statements.py` asks every list for 2 rows and
for 25, and the number of statements must be the same. "One of these" can use an index and "none of those" cannot, so queries for
open complaints name the open statuses. The list of all complaints has its index since migration 0044.

Avoid indexing every field; indexes add storage and write cost.

## 11. PostgreSQL and pgvector

PostgreSQL and pgvector are the planned platform. Operational tables and
knowledge vectors may share a database initially but have distinct
lifecycle and access patterns.

Candidate RAG tables: - knowledge sources/documents and version
metadata; - ingestion status/errors; - chunk text/metadata and source
references; - embeddings and index configuration; - tenant/access
metadata where required.

The RAG document defines chunking, embedding model/version, retrieval
filters, re-indexing, freshness, and vector index. Do not store
embeddings in complaint/job records. Similarity is not authorization;
retrieval must enforce access scope.

## 12. Audit, Privacy, and Retention

Audit consequential actions: complaint creation/transitions, approval
decisions/reasons, assignment changes, technician updates, evidence
lifecycle, report generation/review, and privileged changes.

Capture actor, action, target, timestamp, request/correlation ID, and
minimal relevant before/after values. Do not log credentials, tokens, or
unnecessary sensitive content.

Deletion is controlled and in the audit, and never an accidental cascade.

**Audit entries stay as they are (Phase 12, Part C, ADR 0016).** Two triggers on `audit_events` refuse every
`UPDATE` and `TRUNCATE`, and every `DELETE` of an entry that is younger than 36 months. This also holds for direct
SQL and for the owner of the table. So the regular deletion (Part G) needs no way around them. Its own cascades
cannot reach the entries either: the foreign keys of `audit_events` have no `ON DELETE`, so an organization or a person
with entries cannot be deleted. Whoever owns the table can still switch a trigger off, so on a server the app is not the
owner (§13). A migration that has to correct entries switches the trigger off, and says so in its text.

**No words of people in an entry (Part G).** What a person types as a reason is in `audit_reasons` (§4.19). Names and references
of customers, serial numbers, and the kind and dates of a leave are not in `changes`. Entries from before migration 0040 keep
theirs.

### How long everything is kept

Built in Phase 12, Part G (ADR 0016, decisions 86 to 111). The list for programs is `app/domain/retention/data.py`, with every
column. Tests fail when a table or a column with text is missing there, or a table here. "The end" is the moment when the
complaint last became completed, cancelled or rejected (`status_changed_at`).

| Tables | How long | Then |
|---|---|---|
| `complaints`, `complaint_status_history`, `approval_requests`, `approval_decisions`, `work_orders`, `technician_assignments`, `work_order_blockers`, `completion_submissions`, `information_requests`, `information_responses`, `investigation_reports`, `technician_recommendations` | 24 months after the end | The words are emptied, the row stays |
| `complaint_notes`, `work_order_updates` | 24 months after the end | Deleted |
| `evidence_items`, with the file and its preview | 24 months after the end | Deleted |
| `completion_reports` | Stay, as the history of the equipment | Emptied on request |
| `conversations`, `messages`, `agent_runs`, `tool_executions`, `prepared_actions` | 24 months after the end of the complaint and 30 days after the last message; without a complaint 24 months after the last message | Deleted |
| `agent_run_events` | 24 hours | Deleted |
| `api_minutes` | 24 hours | Deleted by the API itself. Only numbers |
| `notifications`, `notification_emails` | 90 days | Deleted |
| `import_jobs`, `import_rows`, with the file | 30 days after the end of the import | The file, its name and the rows are deleted; the counts stay |
| `technician_time_off` | 12 months after its last day | Deleted |
| `audit_events` | 36 months | Deleted |
| `audit_reasons` | 24 months | Deleted |
| `outbox_events`, `event_receipts` | 30 days after sending | Deleted together |
| `idempotency_records` | 30 days (§6) | Deleted |
| `task_failures` | 30 days after they were solved | Deleted; open ones stay |
| `retention_days` | 30 days | Deleted |
| `users`, `organization_members`, `customer_accounts`, `customer_account_members`, `user_invitations`, `assets`, `technician_profiles` | Until somebody asks | Emptied, the row stays |
| `technician_skills`, `technician_regions`, `technician_work_hours` | As long as the technician | Deleted on request |
| `workflow_runs`, `workflow_leases` | With the complaint; nothing about people | Stay |
| `knowledge_documents`, `knowledge_document_models`, `knowledge_doc_versions`, `knowledge_pages`, `knowledge_chunks`, `ingestion_jobs` | An admin decides (ADR 0014) | Stay |
| `organizations`, `skill_catalog`, `service_regions`, `asset_types`, `asset_type_skills`, `work_order_required_skills`, `reference_counters`, `background_signs`, `restores`, `retention_switch`, `erasures` | Nothing about people | Stay |

24 months is the setting `CONTENT_RETENTION_MONTHS`. Nothing is deleted before somebody has switched it on
(`guides/delete-data.md`). An open complaint is never touched, and neither is an ended one while an open one belongs to it or
while it can be reopened.

## 13. Migrations

Use versioned migrations (e.g., Alembic) as the controlled schema-change
mechanism: - reviewed and tested migrations; - no manual production
schema edits; - backward-compatible changes when possible; - deploy
schema before dependent code; - expand-and-contract for risky changes; -
repeatable controlled seed data; - test upgrade paths.

Data rollback may require a forward corrective migration rather than
destructive rollback.

**On a server (Phase 12, Part F, ADR 0016).** Only `python -m app.commands migrate` changes the
database. It wants a backup of the last hour, never runs next to a backup or another migration,
and never goes back: a downgrade deletes data, for example all checkpoints (0021) or the
protection of the audit (0036). Each migration is a transaction of its own. When one fails, the
database is complete at the version before it.

**Who may do what on a server (Phase 12, Part I, ADR 0016).** On a computer for development there is one user for
everything. A server has three, made by `infra/server/postgres/users.sql`, and a superuser who can sign in only inside of the
container of PostgreSQL.

| User | Used by | May |
|---|---|---|
| `fieldops_owner` | `migrate`, `restore` | Owns all tables. No program that keeps running has its password |
| `fieldops_app` | The API, the workers, the dispatcher, beat, and the commands | Read and write rows. In `audit_events` only read, add, and delete (the trigger refuses young ones). `alembic_version` and the versions of the checkpointer only read |
| `fieldops_backup` | The backups | Read everything, write `background_signs`, and make the database for the test of a backup |

`migrate` and `restore` give the rights anew each time (`app/infrastructure/database/rights.py`), so a new table has them, and
an old right does not stay. PostgreSQL wants the right `UPDATE` also for locking a row, so nobody may lock audit entries. Every
new database is a copy of `fieldops_empty`, because only a superuser may add the extension `vector`.

**Rules for a new migration.** The old version of the app still runs when the new version of the
database is there already, and people go on working. `test_migration_rules` runs every migration
after 0037 on a filled database and finds what breaks a rule. An exception needs a reason in
that test.

| Rule | Why, with an example from before |
|---|---|
| Never write a big table anew: no change of a type, and no default that differs for each row | Nobody can use the table meanwhile. 0015 did it with `conversations` |
| An index on a big table only with `create_index` of `migrations/steps.py`, in a migration of its own. Also for a unique rule: first the index, and then `ADD CONSTRAINT ... USING INDEX` | Nobody can save anything while it is built. 0017 built four on `messages` |
| A new check or foreign key on a big table first as `NOT VALID`, and `VALIDATE` in the next migration | All rows are read under a heavy lock |
| Never change all rows in one step. Give a new column a default, or fill it from a command in small steps | 0022 took 74 seconds and 0014 21 seconds with 200,000 complaints, and nobody could save meanwhile |
| A new required column keeps its default until the next release | After 0006, 0007, 0008, 0014, 0015, 0018 and 0030 the old app could not save any more |
| A column or table goes only in the release after the one that no longer uses it | The old app still reads it |

**Each migration after 0045 says which app works with it** (ADR 0016, decision 148):

```python
# The oldest app that works with the database after this: the one whose newest migration is this.
# None: only the new app does. Then a release stops the app, and there is no way back.
oldest_app = "0045"
```

`fieldops release` and `fieldops back` read it. Mostly it is the migration before this one, or the same as there. When a
column goes that no app has used since 0047, it is `"0047"`, and somebody who jumps over a version is stopped instead of
broken. When the version that stopped using it had no migration of its own, nobody can name it: then write `None`.
`test_releases` fails when it is missing, `test_migration_rules` tries the rules for every migration that is not `None`, and
CI runs the version before with the new database (`tests/server/test_release.py`).

A lock is waited for at most 5 seconds. Whoever waits for a heavy lock makes everybody wait who
comes after: before, one long read held up a migration without end, and all people behind it.
`migrate` tries again five times.

## 14. Candidate Table Inventory

This is a starting inventory, not a commitment to create every table
immediately.

  Table                      Purpose
  -------------------------- -----------------------------------
  organizations              Tenants (service companies)
  organization_members       Staff membership and role per organization
  users                      Identity/profile reference
  customer_accounts          Customer accounts (belong to an organization)
  customer_account_members   Account membership
  technician_profiles        Technician operational profile
  skill_catalog              Normalized skills
  technician_skills          Qualifications
  service_regions            Named service areas
  technician_regions         Regions a technician covers
  technician_work_hours      Weekly working hours
  technician_time_off        Leave and unavailability
  asset_types                Equipment types
  asset_type_skills          Skills an equipment type needs
  user_invitations           Invitations to sign in
  import_jobs                CSV import runs
  import_rows                Per-row import results
  assets                     Customer equipment
  conversations              Chat sessions
  messages                   Conversation history
  agent_runs                 Tries to answer a message
  agent_run_events           What the stream of a run shows (24 hours)
  prepared_actions           What the assistant has prepared for a click
  tool_executions            What a run looked up or did
  complaints                 Core complaint
  complaint_details          Optional structured details
  complaint_status_history   Lifecycle audit
  complaint_notes            Customer details added to an open complaint
  approval_requests          Human approvals
  approval_decisions         One permanent decision per request
  work_orders                Authorized work
  work_order_required_skills Skills a work order needs
  technician_assignments     Assignment history
  work_order_updates         Progress
  work_order_blockers        Why a technician cannot go on
  evidence_items             File metadata
  completion_reports         Report versions
  investigation_reports      Persisted investigation findings
  technician_recommendations Ranked technician candidates
  completion_submissions     Technician completion data
  information_requests       Requests for information from a person
  information_responses      Answers submitted to those requests
  notifications              What a person hears of in the app
  notification_emails        Delivery of notifications by email
  knowledge_doc_versions     Knowledge document versions
  ingestion_jobs             Ingestion progress and errors
  task_failures              Durable failed-task records
  background_signs           Signs of life of the background work
  api_minutes                Requests, errors and slow requests of the API, minute by minute
  restores                   When the database came back from a backup
  audit_reasons              What people typed beside an audit entry
  erasures                   Deletions that somebody has asked for
  retention_switch           Whether old data is really deleted
  retention_days             How much was due on each day
  workflow_runs              Business-linked workflow metadata
  workflow_leases            Execution lock per workflow run
  idempotency_records        Duplicate request protection
  outbox_events              Durable event dispatch
  event_receipts             Events already handled by a consumer
  audit_events               Audit trail
  knowledge_documents        RAG source metadata
  knowledge_document_models  Equipment models of a document
  knowledge_chunks           Chunk text/metadata/vector
  knowledge_pages            Text of each page as it was read

## 15. Domain decisions and open items

**Decided**

-   A complaint has at most one open work order in the MVP. A return visit creates a new work order after the previous one closes (§4.8, §4.18).
-   An asset may be unknown at intake. The customer picks from their registered assets, and the work order's required skills come from the asset type (§4.17).
-   Tenant = organization. Customer accounts belong to an organization and may have several users. Row-level security is deferred, and `organization_id` is mandatory on every operational row (§4.0).
-   Complaint, approval, assignment, work-order, and report statuses and transitions are fixed in §4.6.
-   All approval types share `approval_requests`, and each request has at most one `approval_decisions` row (§4.7, ADR 0004).
-   Technician availability comes from admin-entered weekly work hours and time off, plus derived workload, with a per-technician active-job cap. There is no external calendar sync in the MVP (§4.17).
-   Severity and priority have fixed values (§4.5). There is no complaint category, because the asset type says what kind of equipment it is (ADR 0006).

**Still open** (business or domain decisions, not details to guess in migrations)

1.  Audit data requirements. The periods are in ADR 0016.

Backups are in Doc 11 §15. How long data is kept is in §12. Files are in a local folder. A cloud store is needed only for several machines.

## 16. Summary

-   PostgreSQL is authoritative for operational business state.
-   Customers report a problem with the form or in the chat. In the chat,
    `create_complaint()` only prepares it, and the customer confirms.
-   Complaints, approval decisions, assignments, job updates, evidence
    metadata, reports, and audit history are durable relational records.
-   Workflow checkpoints preserve execution progress but do not replace
    domain state.
-   Transactions stay short; AI calls, human waits, and external
    delivery happen outside transactions.
-   Idempotency, guarded transitions, and transactional outbox address
    retries and concurrency.
-   Files live in object storage with metadata/access-controlled
    references in PostgreSQL.
-   pgvector supports knowledge retrieval; similarity never grants
    access.
-   Exact physical schema and state transitions are finalized after
    domain questions are answered, then implemented through migrations.
