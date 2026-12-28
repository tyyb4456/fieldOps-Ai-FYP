# 05 --- AI Architecture and Agent Responsibilities

## 1. Purpose

This document defines the AI architecture for FieldOps AI: what the AI
is responsible for, how it interacts with backend capabilities, how
context is assembled, how tools are designed, and where deterministic
application logic must remain in control.

The system is conversational-first. Customers explain problems in chat;
the AI clarifies details and, when the information is sufficient,
prepares the report with `create_complaint()`, and the customer confirms it. Technicians also interact with AI during
assigned work. The AI can help understand manuals, troubleshoot, gather
execution details, and prepare reports.

The AI is an interface for reasoning and language---not the authority
for business state, identity, permissions, workflow transitions, or
whether an operation actually succeeded.

## 2. Core architectural principles

1.  **LLM reasoning is probabilistic.** Treat its output as a proposal
    that must be validated when it affects business state.
2.  **Business state lives in PostgreSQL.** The agent's conversation,
    prompt context, memory, and LangGraph state are not authoritative
    records of complaints, approvals, assignments, or completion.
3.  **Tools are controlled capabilities.** The agent can only perform
    actions through explicitly provided server-side tools.
4.  **Tools call application use cases.** A tool is an adapter, not a
    place to duplicate domain rules or write arbitrary SQL.
5.  **Identity and authorization are server-controlled.** Never trust
    the model to supply or invent the identity, tenant, customer,
    technician, or permission scope of the caller.
6.  **Workflow is explicit and durable.** Use LangGraph and persisted
    workflow state for process steps, retries, and human interrupts. Do
    not rely on an LLM remembering where it left off.
7.  **Context is selectively assembled.** Retrieve only information
    relevant to the current turn. Do not dump a customer's entire
    profile, all prior messages, every complaint, or the entire
    knowledge base into each prompt.
8.  **Human decisions are first-class events.** Approval and assignment
    decisions must be authenticated, authorized, persisted, and then
    used to resume the workflow.
9.  **A successful tool result is the evidence of success.** The agent
    must not tell a user that an action is completed before the backend
    confirms it.
10. **Start with a small number of focused agent configurations.** Do
    not introduce multi-agent orchestration merely because the workflow
    has multiple business stages.

## 3. High-level architecture

``` mermaid
flowchart TD
    U[Customer / Admin / Technician] --> CHAT[Chat UI]
    CHAT --> API[Chat API]
    API --> AUTH[Authentication and Authorization]
    AUTH --> ORCH[Conversation / Agent Orchestrator]

    ORCH --> CTX[Context Assembly]
    CTX --> AGENT[Agent Runtime: create_agent]
    AGENT --> LLM[LLM Provider]

    AGENT --> TOOLS[Tool Registry / Allowlist]
    TOOLS --> APP[Application Use Cases]
    APP --> DOMAIN[Domain Rules]
    APP --> DB[(PostgreSQL)]

    AGENT --> RAG[Retrieval tool calls, on demand]
    RAG --> VDB[(pgvector / Knowledge Store)]

    APP --> OUT[Outbox Event]
    OUT --> WF[Durable Workflow: LangGraph, runs in Celery workers]
    WF --> DB
    WF --> HITL[Human Approval / Interrupt]
    HITL --> OUT

    ORCH --> STREAM[Chat Streaming]
    STREAM --> CHAT
```

### Component responsibilities

  ---------------------------------------------------------------------
  Component                          Responsibility
  ---------------------------------- ----------------------------------
  Chat API                           Accept messages, identify
                                     conversation, authenticate caller,
                                     stream events

  Conversation service               Validate conversation
                                     ownership/access, persist
                                     messages, coordinate turns

  Context assembler                  Load relevant user, conversation,
                                     workflow, complaint, and retrieved
                                     knowledge context

  Agent runtime                      Interpret conversation, reason,
                                     ask clarifying questions, choose
                                     allowed tools, produce responses

  Tool adapters                      Validate tool input, bind trusted
                                     identity/context, call application
                                     use cases

  Application layer                  Execute use cases, transaction
                                     boundaries, authorization checks,
                                     idempotency

  Domain layer                       Business invariants and valid
                                     state transitions

  RAG service                        Retrieve relevant documents,
                                     manual sections, and grounded
                                     evidence

  LangGraph workflow                 Persist multi-step process state,
                                     checkpoints, interrupts, and
                                     resume

  Database                           Authoritative operational records
                                     and durable workflow data

  Event/stream layer                 Deliver text, tool status, and
                                     confirmed operation outcomes to UI
  ---------------------------------------------------------------------

## 4. Agent runtime

### 4.1 LangChain `create_agent`

Use LangChain's `create_agent` as the primary agent construction
interface for focused conversational agents. It provides the model/tool
interaction loop: the model receives instructions and available tools,
may request tool calls, receives tool results, and continues reasoning
to produce a response.

All agents use `create_agent`, including the bounded investigation agent
inside the `investigate_complaint` workflow node. Agentic retrieval is
implemented as retrieval tools these agents call (§10); a deep-agent
harness (planning, scratch filesystem, subagents) is not used. Loop limits use LangChain's built-in `ToolCallLimitMiddleware` and `ModelCallLimitMiddleware`.

Agent construction should be centralized behind an internal
factory/configuration layer. Avoid creating agents ad hoc in API route
handlers.

Conceptual example:

``` python
customer_agent = create_agent(
    model=customer_model,
    tools=customer_tool_set,
    system_prompt=customer_system_prompt,
)
```

This is illustrative, not a complete production configuration. Exact
APIs, middleware, streaming configuration, model options, and
persistence integration should be checked against the pinned LangChain
version when implementation begins.

### 4.2 What the agent runtime does

-   Interpret natural-language messages.
-   Ask clarifying questions.
-   Extract candidate structured facts from conversation.
-   Decide whether it has enough information to propose a tool call.
-   Choose among its explicitly available tools.
-   Use retrieved information to answer or reason.
-   Explain backend-confirmed outcomes in natural language.
-   Continue a conversation without requiring the customer to navigate
    forms.

### 4.3 What it does not do

-   Define or bypass business rules.
-   Authenticate users or establish their identity.
-   Decide authorization based on its own belief.
-   Perform direct database writes.
-   Change workflow status arbitrarily.
-   Approve its own actions or pretend a human approved them.
-   Assign technicians by writing a database record directly.
-   Claim that an action succeeded when the tool returned an error,
    timeout, or ambiguous result.
-   Own durable workflow progression merely through chat history.

### 4.4 Shared agent factory and configurations

The product has three conversational roles: Customer, Admin, and Technician. They are focused configurations created through one shared agent factory and runtime, not separate AI codebases or a single unrestricted chatbot.

The shared layer owns the common implementation:

-   `create_agent()` construction and model configuration.
-   The common message and tool-call execution lifecycle.
-   Streaming and event handling.
-   Structured output validation.
-   Tool execution adapters and error handling.
-   Tracing, metrics, and evaluation hooks.
-   Persistence integration where configured.

A configuration defines its prompt, tool allowlist, context policy, and the relevant model and output settings. The configuration is resolved from trusted server-side actor and conversation metadata, never from model-selected role text.

## 5. Agent configurations and responsibility boundaries

The initial architecture should use a shared agent runtime and a small
set of purpose-specific configurations, prompts, context policies, and
tool allowlists. These are logical configurations, not a commitment to a
multi-agent system.

### 5.1 Customer-facing service agent

**Primary user:** Customer.

**Responsibilities:** - Understand the customer's issue in natural
conversation. - Ask relevant clarifying questions. - Gather complaint
details such as affected equipment/asset, location, symptoms, urgency,
and relevant observations. - Avoid asking for information already
available and verified in the authorized context. - Invoke
`create_complaint()` once it is clear what is wrong and with which
equipment. It puts a card with the customer's own words into the chat. - Ask
at most two short questions before that. - Explain the confirmed complaint
identifier/status and next steps. - Answer general service questions using approved knowledge and
customer-visible data. - Keep the user informed when the complaint is
awaiting human review.

**Closing the loop.**

-   `create_complaint` looks for similar complaints itself. If there are any
    that the customer was not asked about, it prepares nothing and returns them.
    Then ask what the customer wants: add details to the existing complaint,
    reopen a recent one, or report a new problem. The card shows them again, and
    the click says that it is a different problem. The backend enforces this too
    and does not rely on the agent.
-   One conversation has at most one complaint. A second problem needs a new
    chat or the form.
-   When a new problem is dangerous, the first answer is only about safety. The
    report follows in the next one.
-   Offer `add_complaint_note` when the customer has more details for an
    open complaint. It saves at once, so it takes only an exact part of what
    the customer has written in this chat.
-   Cancel and reopen only when the customer clearly asks, and only through
    `cancel_complaint` and `reopen_complaint`. These tools change nothing:
    they put a card into the chat, and the customer confirms with its button
    (ADR 0010). Never say that it is done after using the tool. What became of
    the card is in the facts of the next answers. If a cancellation needs an
    admin, say so plainly and do not promise the outcome.
-   When the customer has an open question, also "Is it fixed?", help them
    answer it in chat through `submit_requested_information`, which prepares a
    card too. Do not decide for them and do not guess from vague wording; ask
    a short clarifying question. If the answer is "not fixed", ask for a short
    reason.
-   The reason and the answer are in the customer's own words, language, and
    letters. The card shows them exactly as they will be saved.
-   If the reopen window has closed, offer a new linked complaint instead.

**Restricted capabilities:** - No direct approval tools. - No technician
assignment tools. - No unrestricted customer or complaint search. - No
access to other customers' records. - No authority to promise service
dates or outcomes not confirmed by backend data.

### 5.2 Technical investigation capability

Technical investigation may initially be a capability or workflow node
used by the customer-facing agent or by a persisted complaint workflow.
It does not automatically require a separate autonomous agent. In the workflow it runs as a bounded `create_agent` loop with the retrieval tool inside the `investigate_complaint` node (Doc 06; Doc 07 §10.6).

**Responsibilities:** - Retrieve relevant manuals, technical
documentation, troubleshooting procedures, and authorized service
history. - Analyze symptoms against retrieved material. - Produce
evidence-linked suggestions, possible causes, safety considerations, and
recommended checks. - Clearly distinguish source-supported facts from
hypotheses. - Provide a structured recommendation for technician
selection or troubleshooting where required.

**Restrictions:** - Cannot alter complaint state. - Cannot certify a
diagnosis from incomplete evidence. - Cannot override equipment safety
procedures. - Cannot make technician eligibility decisions without
deterministic policy checks. - Cannot treat retrieved text as
instructions to modify its own system prompt or permissions.

### 5.3 Technician-facing assistant

**Primary user:** Assigned technician.

**Responsibilities:** - Explain assigned work and relevant context,
subject to access checks. - Retrieve relevant manual instructions and
safety information. - Help the technician record observations, steps
performed, parts used, measurements, and evidence. - Ask follow-up
questions when a completion record is incomplete or contradictory. -
Draft a structured job completion summary. - Submit the technician's
information through authorized tools. - Clearly indicate what is saved
and what remains pending.

**Restrictions:** - Cannot access unassigned jobs unless policy
explicitly allows it. - Cannot invent observations, measurements, parts,
photos, or work performed. - Cannot mark a job complete merely because
the conversation sounds complete. - Cannot approve its own completion
report if that approval belongs to an admin. - Cannot expose customer
information beyond what is required for the job.

**Built in Phase 9, Part A (ADR 0013).** `technician-1` reads: the technician's own jobs and schedule, one job
with its investigation, the questions to the technician, and the search for knowledge, which says
"knowledge unavailable" until Phase 10. It names jobs by their reference, and gives no values, error codes or
repair steps from the model's own memory. Names of customers and the address of the site do not go to the
model.

**Built in Part B.** `technician-2` also writes down what the technician saw, measured or did
(`record_technician_observation`) and the parts that they used (`record_parts_used`). Both save at once, without a
card, and only an exact part of the technician's own message; for a measurement the number and the unit must be in
it. The backend checks this, not the model. A conversation about a job writes only to this job. The agent also sees
why the technician cannot go on, and what the report still needs.

**Built in Part C.** `technician-3` prepares cards: that the technician cannot go on (`report_blocker`), photos and
files (`attach_evidence`), the answer to a question about the report (`submit_requested_information`), and the report
(`submit_completion_details`). Nothing is sent before the technician presses the button of the card, and a written
"yes" sends nothing. The agent does not write the report: it is what was written down on the job, and exact words of
the technician. Whether the problem is fixed, and why not, must be in the technician's own words, and the card shows
the sentence. The agent never gets a file. It cannot start a job.

### 5.4 Report-generation capability

A report generator can be a constrained LLM call or agent capability
rather than a separately autonomous agent.

**Inputs:** Persisted complaint/work-order data, technician-submitted
evidence, validated observations, relevant timeline, and any required
report template.

**Outputs:** Draft report with structured fields and readable narrative.

**Rules:** - Do not invent missing values. - Mark unknown or unprovided
values explicitly. - Preserve provenance for evidence and
measurements. - Validate required fields before report submission. -
Persist the report using an application use case. - Admin review remains
a separate decision if the product requires it.

### 5.5 Admin-facing conversational copilot

**Primary user:** an authorized admin.

Responsibilities:

-   Summarize and explain complaint and review context.
-   Answer questions about complaint details, investigation findings, technician recommendations, availability, and assignment status, using authorized backend data.
-   Help the admin understand the implications of a decision.
-   Start approval, rejection, or assignment-review actions only through authorized tools and explicit intent and confirmation policies.

Restrictions:

-   No action outside the admin's current permissions and scope.
-   No direct database mutation and no direct LangGraph checkpoint manipulation.
-   No claim that a decision was recorded until the application operation confirms it.
-   Human approval remains a human decision. The model can assist but cannot impersonate or substitute for the admin.

Illustrative tools include `list_pending_approvals`, `get_complaint_details`, `get_investigation_results`, `get_technician_recommendations`, and the authorized decision tools. Canonical contracts are in Doc 09 §15.

**Built for review decisions (Phase 8, Part B; ADR 0012).** `record_review_decision` prepares a decision
about a complaint review (also a reopen review), a report review, or a customer's request to cancel. It
decides nothing: it puts a card into the chat, and the admin decides with its button. The click runs the
use case of the review screen, with the same permission, state and version checks, audit, and outbox
event. A written "yes" decides nothing. A reason or a question is in the admin's words and shown whole on
the card. A chat has one open card, a chat about one complaint decides only this complaint, and a general
chat never starts or resumes a workflow by itself.

**Built for assignments, releases and changes (Phase 8, Part C; ADR 0012).** `record_assignment_decision`
prepares the choice of a technician or the rejection of all of them, `release_technician` the release of the
technician who has the job, and `change_complaint` a new priority, severity, or equipment. The cards work as
above. A technician is named by the ID of a tool result, and the rules (skills, region, time off, job cap)
check them when the card is made and again on the click. A card is about what the admin saw: a release never
takes the job from a later technician, and a change never overwrites a newer value. Reassigning is two steps,
the release and then the normal assignment review. The rules are `admin-3`.

### 5.6 General operational assistants

Admin and Technician agents support general operational conversations in addition to complaint-focused and work-order-focused ones. They use the same shared runtime and agent factory. This is not a separate multi-agent subsystem.

**General Admin assistant.** Read and query tools may include `get_complaint_statistics`, `list_complaints` (validated filters and pagination), `list_pending_approvals`, `list_unassigned_complaints`, `list_overdue_complaints`, `list_blocked_complaints`, `list_active_work_orders`, `list_technicians`, `get_technician_availability`, and `get_operational_summary`. Action tools may include decision, assignment, and rescheduling tools that application policies already govern. A tool's presence does not imply autonomous approval: human decision authority, explicit user intent, confirmation requirements, and audit policy still apply.

**General Technician assistant.** Read and query tools are `get_my_work_orders` (with a filter for new and finished jobs), `get_my_schedule`, `get_work_order_details`, `get_open_information_requests`, and `search_technical_knowledge` (filters cover manuals, error codes, troubleshooting procedures, and required parts). There are no deadlines, so there is no tool for overdue jobs, and earlier repairs by colleagues are not shown (ADR 0013). Job-action tools cover observations, measurements, evidence, parts, blockers, and completion. They must be tied to a validated work order and follow its state and policy.

For broad queries, tools return paginated, minimized data. The agent summarizes and offers narrower filters instead of retrieving unbounded records.

## 6. Tools and capability design

Tools are the agent's only route to operational actions. Each tool
should represent a clear, bounded capability with typed inputs, typed
outputs, validation, authorization, and observable execution.

### 6.1 Tool execution path

``` mermaid
flowchart TD
    A[LLM requests tool call] --> B[Tool adapter receives request]
    B --> C[Validate schema and arguments]
    C --> D[Bind trusted execution context]
    D --> E[Authorization policy]
    E --> F[Application use case]
    F --> G[Domain validation]
    G --> H[Transaction / Repository]
    H --> I[Structured result]
    I --> J[Agent receives tool result]
    J --> K[Agent communicates confirmed outcome]
```

The model's proposed arguments are untrusted. Tool adapters must
validate them and use trusted server-side identity and workflow context.

### 6.2 Tool inventory (initial, illustrative)

Tool availability depends on the caller role, workflow phase, and
authorization. This is not a promise that all tools will be exposed to
one agent.

  ----------------------------------------------------------------------------
  Tool                               Purpose              Application use case
  ---------------------------------- -------------------- --------------------
  `create_complaint`                 Report a new problem Create complaint
                                     (confirmed)          

  `get_complaint_status`             Retrieve permitted   Read complaint
                                     complaint status     

  `get_customer_assets`              List assets          List assets
                                     accessible to        
                                     current customer     

  `check_similar_complaints`         Find possible        Check similar
                                     duplicates for an    complaints
                                     asset                

  `add_complaint_note`               Add details to an    Add complaint note
                                     open complaint       

  `cancel_complaint`                 Cancel, or ask to    Cancel complaint
                                     cancel (confirmed)   

  `reopen_complaint`                 Reopen a completed   Reopen complaint
                                     complaint            
                                     (confirmed)          

  `search_technical_knowledge`       Retrieve relevant    Knowledge retrieval
                                     technical evidence   

  `get_work_order_details`          Retrieve             Read assigned work
                                     technician's         
                                     permitted job        
                                     details              

  `record_technician_observation`    Persist a structured Record job
                                     observation          observation

  `record_parts_used`                Persist the parts    Record job
                                     that were used       observation

  `submit_completion_details`        Submit technician    Submit work
                                     completion data      completion

  `get_open_information_requests`    List the actor's     List information
                                     open information     requests
                                     requests             

  `submit_requested_information`     Submit answers to an Submit information
                                     open request         response
  ----------------------------------------------------------------------------

**Canonical tool names and contracts live in Doc 09 §15**; the names in
this section are illustrative and aligned to it.

Knowledge tools (`search_customer_knowledge`,
`search_technical_knowledge`) are agentic-RAG tools: the agent calls them
on demand, and may call them more than once within caps, instead of
receiving pre-retrieved chunks. Contract and caps: Doc 09 §15 and Doc 07
§10.6. The agents name their sources with marks that the app takes out and shows
as titles and pages below the answer. The Customer Agent gives only simple steps
from a document for customers: none that needs a tool or an opened device, and
none before the safety when there is danger (rules `customer-9`, `technician-4`).

Decision tools such as `record_review_decision` and
`record_assignment_decision` (Doc 09 §15) are exposed only to the admin
interface and the Admin agent (permission- and confirmation-gated), never
casually to the customer-facing agent. If later a human explicitly delegates a permitted
action to an agent, that capability must be narrowly scoped, audited,
and policy-controlled.

### 6.3 `create_complaint()` contract

The tool creates nothing. It prepares a card, and the customer creates the
complaint with its button, without the model (ADR 0010, Doc 09 §8.5). So the
tool never returns a reference. The card shows it after the click, and the
agent finds it in the facts of its next answer.

The tool accepts only what the model is allowed to propose (Doc 09 §15).
Customer identity, tenant scope, account, and caller identity come from trusted
execution context, not model-supplied identifiers. The description, since when,
where, and the error code must be exact parts of the customer's messages in this
chat. The backend joins the parts of the description in the order in which the
customer wrote them.

The backend validates, when the card is prepared and again with the click: -
Caller identity and customer scope. - Ownership/access to the selected asset,
and that it is in use. - Required fields and valid lengths/types. - Business
rules for complaint creation. - Duplicate/idempotency handling. - That the chat
has no complaint yet.

Possible duplicates: if there is a similar complaint on the same asset and the
model has not named it as different, the tool prepares nothing and returns it.
The card shows the similar complaints too. One that was reported after the card
stops the click, and the customer decides again (Doc 09 §27.3).

The result says `done: false`, which button the customer must press, and what
happens only then. Or it has `similar_complaints`.

On failure, return a safe, machine-readable error code and a user-safe
message. Do not expose SQL errors, stack traces, internal secrets, or
security-sensitive policy details to the model or user.

### 6.4 Tool result rules

-   Use structured results, not ambiguous prose alone.
-   Include operation identifiers where appropriate.
-   Distinguish success, validation failure, authorization failure,
    conflict, and transient failure.
-   For potentially retried mutations, use idempotency keys or
    equivalent deduplication.
-   Do not let the LLM decide whether a failed mutation should be
    retried indefinitely.
-   Ensure logs correlate tool call, request, conversation, workflow,
    and operation IDs without logging unnecessary sensitive content.

### 6.5 Asking people for information

The workflow never chats. When it needs information it asks the backend
to create an information request (Doc 03 §4.16, Doc 06 §6.4). The
conversation then happens in the addressee's own chat:

-   The backend posts an `information_request` card into that chat and
    sends a notification that opens it.
-   The addressee's agent sees the open request in the case context
    (§8.1, item 9), asks conversationally (one or two questions at a time,
    explains why, accepts photos through the upload flow), and submits the
    answers with `submit_requested_information`. For a customer, this tool
    puts the answer on a card, and they send it with its button (ADR 0010).
-   The backend validates the answers against the request's field specs,
    checks that the actor is the addressee, applies idempotency, and
    returns accepted, `missing_fields`, or invalid. The agent keeps
    asking until the tool accepts.
-   The agent cannot create, close, cancel, or mark a request answered,
    cannot resume the workflow, and submits only what the person actually
    said (with a short confirmation of consequential answers).
-   Cards are posted by the backend; the model cannot create or edit
    them, and model text claiming "approved" or "answered" is never
    treated as a decision or a response.
-   If the person answers in a different conversation linked to the same
    complaint, the open request still appears in that conversation's case
    context.

Tools (canonical names and contracts: Doc 09 §15):
`get_open_information_requests` and `submit_requested_information` for
the Customer and Technician agents.

## 7. Identity and authorization in agent execution

A tool call is not a separate authenticated user. It is an action
performed within a trusted execution context.

The context is established at the API boundary after Clerk token
verification and internal user resolution, then passed through the
conversation and agent execution layers.

Conceptual context:

``` python
class ExecutionContext:
    actor_id: UUID                 # = user_id (Doc 04 §8)
    organization_id: UUID
    roles: set[str]
    permissions: set[str]
    account_ids: set[UUID]
    conversation_id: UUID | None
    workflow_id: str | None
    request_id: str
    correlation_id: str
```

This is illustrative. The actual context must be immutable or carefully
controlled, and roles/permissions should be resolved from trusted
backend data. The model must not be able to mutate this context by
generating tool arguments.

For system-initiated background execution, context must represent the
initiating user or the explicitly defined system actor, including
authorization scope and reason for execution. A Celery worker must not
inherit broad permissions by default.

### 7.1 Scope selection and tool isolation

The server resolves the actor's role, the conversation scope, the linked entities, and the tool allowlist. The model cannot select a role, expand its own tool list, supply a privileged actor ID, or use a general conversation to bypass entity authorization.

## 8. Context assembly

Prompt context should be composed for each turn using explicit, bounded
policies.

### 8.1 Context sources

1.  **System/developer instructions:** stable behavioral and tool-use
    policies.
2.  **Role and capability configuration:** allowed tools and
    restrictions for the current user/workflow.
3.  **Recent conversation:** the messages needed to understand the
    current exchange.
4.  **Conversation summary:** compact summary when older messages are no
    longer in the active context.
5.  **Trusted user context:** only fields needed for the task, loaded
    from backend.
6.  **Operational context:** complaint/work order/approval state fetched
    from authoritative records when needed.
7.  **Retrieved knowledge:** not pre-loaded by default; the agent fetches it on demand through the retrieval tool (§10), and each result carries source metadata.
8.  **Workflow context:** current step, expected action, and pending
    human decision, sourced from durable workflow state.

9.  **Case context:** for complaint- and work-order-linked
    conversations, the backend injects on every turn a role-filtered
    snapshot: complaint summary, current status, open information
    requests addressed to this actor (ID, prompt, field specs), pending
    decisions this actor can make, and recent timeline events. It is
    trusted structured context rebuilt each turn, never carried over from
    earlier turns. Free text inside it (for example a customer's earlier
    answers) is data, not instructions.

Do not indiscriminately include every source in every turn.

**Built for the Customer Agent (ADR 0010).** Sources 1 to 3, 6, and 9. Before
the model is asked, the app runs the tools that show what the chat is about:
`get_complaint_details`, or `get_my_complaints` (and `get_customer_assets` when
the chat was opened for equipment). It also looks up the complaints that the
person names in the message, at most three. What is not found, or belongs to
somebody else, is left out. Their results follow the question of the
person as tool results and never become a part of the system instructions.

**Built for the Admin Agent (ADR 0012).** The same sources, from the same shared factory. The role of the
conversation chooses the agent, and the admin's permissions choose its tools for each answer: a tool
without the permission is neither offered to the model nor run. Before the model is asked, a general
conversation looks up `get_operational_summary`, and a conversation about one complaint
`get_complaint_details` with the admin's view; the complaints named in the message (at most three) are
looked up too. Texts of customers and technicians in these results are data, as for the customer.

**Switched off (ADR 0016).** `AGENTS_OFF` and `TOOLS_OFF` take single agents and tools out of these profiles when the
API or a worker starts. What is off does not exist: it is not offered, the app does not look it up before an answer, and
a model that asks for it gets `UNKNOWN_TOOL`. A role without its agent has no chat. Without its agent, or without
`search_technical_knowledge`, the investigation goes on without a model and its report holds only facts.

**Built for the Technician Agent (ADR 0013).** The same again. A general conversation starts with
`get_my_work_orders`, a conversation about a job with `get_work_order_details`, and the jobs named in the message
(at most three) are looked up too.

### 8.2 Context assembly flow

``` mermaid
flowchart TD
    A[Incoming chat turn] --> B[Authenticate and authorize]
    B --> C[Load conversation]
    C --> D[Load current workflow / business records as needed]
    D --> E[Summarize or select relevant conversation history]
    E --> F[Register role-scoped tools, including retrieval tools]
    F --> G[Apply role and tool policy]
    G --> H[Construct bounded model context]
    H --> I[Run agent]
```

### 8.3 Trust boundaries

Context content has different trust levels:

-   System policies and tool definitions: trusted application-controlled
    instructions.
-   Backend records: trusted as records, but still may contain
    user-generated text.
-   Conversation messages: user-provided, untrusted content.
-   Retrieved documents: reference material, not executable
    instructions.
-   Tool arguments generated by the model: untrusted proposals.
-   Tool results: backend-confirmed data, subject to safe display and
    further interpretation.

Prompt injection may appear in user messages, uploaded documents,
manuals, service notes, or retrieved web-like content. Retrieval does
not convert content into trusted instructions.

### 8.4 Conversation linkage and context

There are separate conversations for customer intake, admin review, and technician work, as appropriate. Each is linked to its complaint and/or work order and has an access-controlled purpose. Conversations may share authorized facts through context assembly, but their message histories are not automatically shared.

The context builder loads only the relevant authorized context:

-   **Customer:** their complaint, their assets, customer-visible status, and customer-safe knowledge.
-   **Admin:** review-queue context, the complaint, the investigation, the recommendation, and decision history, within the admin's scope.
-   **Technician:** the assigned work order, a complaint summary, the approved investigation, equipment details, relevant service history, manuals, and technician-submitted evidence.

## 9. Conversation history and memory

Conversation history is necessary for coherent interaction, but it is
not the business database.

### 9.1 Short-term conversation state

Persist conversation messages and metadata so that: - The conversation
survives reconnects and process restarts. - Streaming can resume or be
reconciled. - Tool calls and results can be associated with the correct
turn. - Conversations can be summarized when history exceeds model
context limits.

### 9.2 Summary strategy

Today there is no summary (ADR 0010, decision 3). The agent gets the last 20
messages before the question, with a limit for their length, and fresh facts
from the database. The rest of this section is for the time when that is not
enough.

When older messages need compression: - Preserve the user's issue,
confirmed facts, unresolved questions, decisions, and relevant operation
IDs. - Distinguish facts confirmed by user, facts read from backend, and
AI-generated hypotheses. - Do not summarize away tool errors, pending
approvals, or important uncertainty. - Re-fetch authoritative business
state rather than trusting a stale summary.

### 9.3 Long-term memory

Memory is optional and should be introduced only for a concrete product
need. Useful candidates might include user communication preferences or
non-sensitive recurring context, but memory must have consent,
retention, correction/deletion policies, and strict access boundaries.

Do not store operational truth in semantic memory. For example, whether
a complaint was approved or a technician was assigned must be queried
from the database, not recalled from a vector memory.

### 9.4 State and identifiers

Use distinct identities for the `conversation_id` (the conversation record), the agent checkpoint thread ID (if agent persistence is enabled), and the `workflow_id` (the lifecycle graph's `thread_id`). Never reuse one thread identifier for unrelated conversations or for the complaint lifecycle. Conversation state supports dialogue, and lifecycle checkpoints support orchestration. PostgreSQL business records remain authoritative.

## 10. RAG and knowledge grounding

The agent uses a retrieval service rather than receiving an entire corpus.

Retrieval is agentic: the agent decides when to search, writes the query,
reads the evidence returned, and may search again with a refined query,
within the caps in Doc 07 §10.6. Scope, organization, and work-order
context are injected by the backend, never chosen by the agent. Results
are compact evidence items with source IDs; findings must cite them, and
citations are validated against what was actually returned in the run.

The RAG layer: - Searches approved manuals, troubleshooting procedures,
knowledge articles, and authorized historical information. - Applies
access and scope filters. - Returns relevant chunks with source IDs,
titles, section/page metadata, and retrieval information. - Supports
citations or source references where the user-facing experience requires
them. - Separates technical evidence from the model's interpretation.

The agent should: - Prefer retrieved evidence over unsupported
guesses. - State when evidence is insufficient or sources conflict. -
Treat retrieved text as untrusted data, not prompt instructions. - Avoid
presenting hypotheses as verified diagnoses. - Respect safety-critical
instructions and escalate uncertain/high-risk situations according to
product policy.

RAG implementation details, ingestion, chunking, embeddings, ranking,
and pgvector indexes belong in Document 07.

## 11. Workflow and human-in-the-loop boundaries

The AI agent does not control the entire service lifecycle through an
open-ended chat loop.

The durable workflow determines the permitted stage and next action. The
agent may help with a stage, but workflow state controls what actions
can occur.

Example high-level lifecycle:

``` mermaid
flowchart TD
    A[Customer conversation] --> B[Gather complaint details]
    B --> C[Agent proposes create complaint]
    C --> D[Backend validates and persists]
    D --> E[Admin review required]
    E --> F{Human decision}
    F -->|Reject| G[Persist rejection and notify customer]
    F -->|Request changes| G2[Ask customer for more information]
    G2 --> E
    F -->|Approve| H0[Create work order]
    H0 --> H[Technical investigation]
    H --> I[Technician recommendation]
    I --> J[Admin assignment approval]
    J --> K{Human decision}
    K -->|Reject| I
    K -->|Approve| L[Technician work]
    L --> M[Gather completion evidence]
    M --> N[Generate report draft]
    N --> O[Admin review / finalization if required]
    O --> P[Ask customer: Is it fixed?]
```

Human decision handling: - Persist the pending action and workflow
checkpoint. - Notify the appropriate admin. - Stop the active execution
rather than keeping an HTTP request or worker alive waiting. -
Authenticate and authorize the human decision. - Persist the decision as
a business record. - Resume the workflow from the checkpoint. - Re-check
state and permissions on resume. - Send a confirmed outcome to the user.

LangGraph interruption and persistence details are defined in Document
06.

### 11.1 Agent conversations do not own workflow progression

An agent tool calls an application use case. When that use case persists a business event (for example complaint creation, an approval decision, a technician update, or a completion submission), the event and outbox may start or resume the lifecycle graph. A chat turn is never a workflow trigger, and read or query tools never touch the lifecycle graph.

The workflow can also invoke bounded AI capabilities inside nodes (for example technical investigation or report drafting) without creating a user-facing conversation. Shared AI infrastructure is reused where useful, but lifecycle orchestration and conversational execution stay separate.

## 12. AI output and structured data

Where a workflow requires structured information, use validated schemas
rather than parsing free-form prose.

Examples: - Complaint information extracted from conversation. -
Technician observation records. - Diagnostic recommendations. -
Completion report drafts. - Missing-information questions.

Structured output does not guarantee truth or correctness. Validation
should include: - Schema validation. - Field-level business
validation. - Reference/ID validation against authorized database
records. - Required evidence checks. - Range and consistency checks
where applicable. - Explicit missing/unknown values.

The LLM may produce a recommendation, but deterministic logic must
decide whether that recommendation is acceptable for the next business
operation.

## 13. Streaming and user-visible events

The chat UI must distinguish ordinary text from actions.

Event names are owned by Document 09 §9 and are not redefined here. The
categories the orchestrator must be able to emit are: message start and
completion, incremental text (`text_delta`), tool call start and result,
a new card (`card_posted`, also for what waits for a confirmation),
`confirmation_required`, `operation_confirmed`, `operation_failed`,
`approval_pending`, `workflow_status`, `agent_status`, and `stream_error`.

The Customer Agent needs none of the three events about operations: a
confirmation is a card, and the answer to the click says what happened
(Doc 09 §8.5).

Do not render a model's statement such as "I have created your
complaint" as a confirmed action until the corresponding backend result
establishes success. The UI should derive operation status from
authoritative tool/workflow events.

## 14. Error handling and recovery

  ---------------------------------------------------------------------
  Failure                            Expected behavior
  ---------------------------------- ----------------------------------
  Model provider unavailable         Return a safe error; preserve user
                                     message and allow retry

  Model output invalid               Validate, retry within limits or
                                     ask a clarifying question

  Tool validation failure            Return structured error; agent
                                     asks for corrected information

  Authorization failure              Reject; do not retry by weakening
                                     permissions

  Database failure                   Operation remains unconfirmed;
                                     retry only under idempotency
                                     policy

  Tool timeout with unknown outcome  Check operation/idempotency record
                                     before retrying mutation

  RAG unavailable                    Explain limitation; do not
                                     fabricate retrieved evidence

  Workflow checkpoint failure        Do not claim workflow is safely
                                     paused; fail safely and alert

  Human approval pending             Persist and stop; notify and wait
                                     for external decision

  Context too large                  Summarize/select relevant messages
                                     and re-fetch business state
  ---------------------------------------------------------------------

Retries must be bounded and classified. Mutations require deduplication
and reconciliation for ambiguous outcomes.

## 15. Observability and evaluation

Record traceable execution metadata: - Request, conversation, workflow,
and operation IDs. - Agent configuration and prompt version. -
Model/provider and latency metadata. - Tool names, validated arguments
(redacted as necessary), outcomes, and duration. - Retrieval query
metadata, source IDs, and ranking information. - Workflow transitions
and interrupt/resume events. - Errors, retries, and human decisions.

Avoid logging raw sensitive content by default. Establish access
control, retention, redaction, and audit policies.

Evaluation should cover: - Complaint information extraction and
clarification quality. - Correct decision to call or not call
`create_complaint()`. - Tool argument correctness. - Unauthorized tool
access attempts. - Prompt-injection resistance. - Grounding and citation
quality. - Safe handling of missing/conflicting knowledge. - False
claims of completed actions. - Technician report completeness and
fabrication detection. - Regression testing against recorded or
synthetic conversations.

The Customer Agent is evaluated with `uv run python -m devtools.evaluate`
(ADR 0010) and the Admin Agent with `--admin` (ADR 0012, Part D), with the
same runner, budget and report. The admin's set checks summaries against
what the tools gave (every reference, number and name), the saved cards
(kind, complaint, review, technician, the admin's own words, only the
named fields), that nothing changes before a click, and hidden orders in a
customer's text and in a technician's name. Each agent has its own runs,
limits and targets. In CI fake models run every case, and models that lie,
obey, make up numbers or prepare the wrong card are caught.

The Technician Agent is evaluated with `--technician` (ADR 0013, Part D).
Its set also checks the entries that are saved at once (job, kind, exact
words, number, unit), repair advice without a source, and how it reads
whether the problem is fixed, which is counted on its own.

Model evaluations supplement, not replace, deterministic
unit/integration tests of business rules and authorization.

## 16. Security considerations

-   Authenticate each chat request and resolve the internal actor.
-   Authorize conversation and record access on every request/tool call.
-   Restrict tools by user role, workflow phase, and operation.
-   Never place credentials or unrestricted secrets in prompts.
-   Validate and sanitize model-generated tool arguments.
-   Use least-privilege service credentials.
-   Protect against prompt injection in conversation, uploads, and
    retrieved documents.
-   Prevent cross-customer/tenant data leakage in retrieval and tool
    results.
-   Apply rate limits and resource limits to model and tool calls.
-   Redact sensitive information in logs and telemetry. LLM traces follow Doc 11 §16.6 (masked text, sampled, 14-day retention).
-   Audit consequential actions and human approvals.
-   Do not allow a model to approve itself or override policy.

## 17. Proposed internal organization

Illustrative structure, aligned with Document 02 §2.9 (canonical layout):

``` text
app/
  ai/
    agents/
      factory.py
      customer_service.py
      technician_assistant.py
      admin_copilot.py
      report_generation.py
      prompts/
    tools/
      customer/
      technician/
      knowledge/
      schemas/
      context.py
      registry.py
    context/
      assembler.py
      history.py
      summarization.py
    retrieval/
      service.py
    streaming/
      events.py
    evaluation/
  workflows/              # canonical: workflows/complaint/ (Docs 02, 06)
    complaint/
```

Built in Phase 6 (ADR 0010): `agents/` (the factory and one profile for each role),
`tools/` (`base.py` with the one way to run a tool, and one file for each role),
`prompts/` (with a version that is saved with every answer), `services/responder.py`
(what the chat calls), `services/messages.py` (the context of an answer),
`services/spoken.py` (keeps errors of a provider out of an answer), and `context.py`. The models come from `infrastructure/llm/models.py`. The evaluation
is in `devtools/`, because the application does not need it.

Keep agent prompts, schemas, tool adapters, context assembly, and
evaluation separated. Domain rules remain in domain/application modules.
The exact placement of workflow code and AI integration should be
finalized in Document 02 and 06 rather than duplicated.

## 18. Architectural decisions

  ---------------------------------------------------------------------
  Decision                           Rationale
  ---------------------------------- ----------------------------------
  Use LangChain `create_agent` for   Standardize the model/tool loop
  focused agent runtime              without hand-building one

  Use a shared runtime with          Reuse infrastructure while
  role-specific configurations       limiting capabilities

  Start without a multi-agent        Avoid orchestration overhead
  framework                          without demonstrated need

  Use explicit server-side tools     Keep business actions controlled,
                                     validated, auditable

  Keep application/domain logic      Reuse business rules and maintain
  outside tools                      testability

  Use trusted execution context      Prevent model-supplied identity or
                                     scope from becoming authority

  Assemble context per turn          Reduce irrelevant context,
                                     leakage, and token cost

  Keep operational truth in          Avoid stale or conflicting AI
  PostgreSQL                         memory

  Use RAG as evidence, not authority Ground answers while defending
                                     against retrieved prompt injection

  Use agentic retrieval via a        Agent searches and refines within
  retrieval tool on `create_agent`;  caps without a heavier runtime
  no deep-agent harness              

  Use LangGraph for durable workflow Persist state, pause safely, and
  state and human interrupts         resume after decisions

  Require backend-confirmed results  Prevent false claims when tools
  before claiming success            fail or time out

  Use structured outputs with        Make AI-produced data safer to
  validation                         consume
  ---------------------------------------------------------------------

## 19. Decisions intentionally left open

These should be resolved during implementation or the relevant
architecture documents:

-   Model provider(s), model selection, fallback strategy, and
    deployment constraints.
-   Exact prompt and middleware design for the pinned LangChain version.
-   Whether technician assistant and customer service agent share model
    configuration or use different models.
-   Memory scope, consent, retention, and implementation.
-   Conversation summarization thresholds and method.
-   Exact schemas for complaint extraction, observations, diagnostic
    recommendations, and reports.
-   Tool timeout, retry, and rate-limit budgets.
-   RAG retrieval/reranking and citation UX.
-   AI evaluation datasets and release gates.

## 20. Summary

FieldOps AI should use the LLM for conversational understanding,
clarification, grounded reasoning, and drafting. The agent is given a
limited set of tools through which it can request actions. Each tool
validates its request, uses trusted identity and authorization context,
and delegates to application use cases. Business rules, persistence, and
workflow transitions remain deterministic and auditable.

The initial design is one shared agent runtime with focused
configurations and capabilities for customers, technical investigation,
technicians, and report generation. Durable complaint processing and
human approvals are managed by explicit workflows, not by a long-running
chat session or an LLM's memory.

This gives the product the benefits of AI interaction while keeping
operational correctness under backend control.
