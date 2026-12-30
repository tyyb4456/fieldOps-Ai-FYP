# 12 — Implementation Plan

## 1. Purpose

This document converts the architecture defined in Documents 01–11 into a practical development roadmap for FieldOps AI.

The goal is to build incrementally, with each phase producing something testable, while avoiding architectural shortcuts that become painful later.

The implementation strategy is:

> Build the foundation first, establish one complete complaint lifecycle, then expand agent capabilities, operational workflows, and integrations.

Prioritize a working end-to-end product over isolated components that have nothing to connect to yet.

## 2. Implementation principles

1. **Vertical slices over disconnected infrastructure:** deliver features through database, backend, API, frontend, and tests.
2. **Business truth before AI:** operational records and deterministic use cases must exist before agents depend on them.
3. **One lifecycle first:** complete a complaint from intake through approval, assignment, execution, and closure before adding breadth.
4. **Keep interfaces explicit:** API contracts, tool schemas, events, and workflow transitions should be defined and versioned.
5. **Test critical rules early:** authorization, tenant isolation, state transitions, idempotency, and approvals are not late-stage tasks.
6. **Avoid premature complexity:** use one backend, one primary database, one agent runtime pattern, and one workflow architecture initially.
7. **Build observable services from the start:** logs, IDs, error categories, and basic metrics should exist before asynchronous complexity grows.
8. **Use AI only where it adds value:** deterministic forms and business rules should not be delegated to an LLM.
9. **Design for mobile-first workflows:** customer and technician experiences must be practical on phones.
10. **Keep production safety in scope:** dev/staging environments, migration discipline, secrets, backups, and release controls should mature with the product.
11. **Prove the risky core first:** before building the rest, throwaway prototypes must show that the workflow can sleep and wake through the outbox and that the retrieval components work (Phase 0.5). A wrong assumption there changes the design, so find out early.
12. **Treat setup data as a feature:** recommendations are only as good as the data behind them. Skills, technicians, customers, and assets are entered through admin screens and CSV import, with checks and a preview, never by hand in the database.

## 3. MVP definition

### 3.1 MVP outcome

A user can report a complaint through a conversational interface, the system creates and tracks it, an administrator reviews and approves it, a technician receives and executes the work, the technician records evidence and completion, and the system produces a report and communicates the outcome.

The MVP should also support basic general-purpose conversations for administrators and technicians, but with a deliberately limited set of safe tools.

### 3.2 MVP roles

- **Customer:** create complaints, view own complaints, continue related conversations, receive status updates.
- **Administrator:** review complaints, approve/reject according to policy, assign technicians, query operational summaries.
- **Technician:** view assigned work, use assistance, record observations/evidence, report blockers, submit completion.

### 3.3 MVP capabilities

| Capability | MVP |
|---|---|
| Authentication | Clerk |
| Authorization | Backend-owned roles, scopes, permissions |
| Tenancy | Organization-scoped data (tenant = organization); RLS deferred |
| Complaint intake | Customer conversation and structured fallback |
| Complaint record | Persisted, validated, tenant-scoped |
| Conversation | Persisted, resumable, linked or general |
| Admin review | Structured review and approval |
| Workflow | Durable lifecycle orchestration |
| Setup data | Admin screens and CSV import for skills, technicians, customers, and assets; invitation-only sign-in |
| Closing the loop | Customer confirms fixed (automatic close after 7 days), reopen, cancel, notes, and duplicate handling |
| Assignment | Admin-controlled technician assignment |
| Technician execution | Work details, observations, evidence, status |
| AI assistance | Role-scoped agents and tools |
| Knowledge | Basic curated knowledge retrieval |
| Notifications | At least in-app status; external notifications can be staged |
| Report | Structured completion report |
| Observability | Logs, request IDs, errors, basic metrics |
| Testing | Unit, integration, authorization, critical E2E |
| Deployment | Development and staging; production preparation |

### 3.4 Explicitly defer

Unless a requirement makes one essential, defer:

- WhatsApp integration.
- Complex multi-agent delegation.
- Full offline-first synchronization.
- Advanced predictive maintenance.
- Automated technician dispatch optimization.
- Extensive analytics/BI.
- Multiple LLM-provider orchestration.
- Sophisticated voice interactions.
- Complex custom workflow builder.
- Large-scale multi-region deployment.
- Fine-tuning models.
- Autonomous approvals or policy exceptions.
- External calendar sync, distance-based routing, and AI-driven setup changes.
- Text-similarity or AI duplicate detection, cancellation fees, and reopen limits beyond the reopen window.

## 4. Development phases

## Phase 0 — Project setup and engineering standards

### Objectives

Create a stable development environment and repository structure.

### Tasks

- Create repository and branch strategy.
- Establish project conventions and code ownership.
- Configure Python and TypeScript toolchains.
- Configure linting, formatting, type checking, and pre-commit checks.
- Establish environment-variable conventions and secret handling.
- Create local development environment.
- Define development, test, staging, and production configurations.
- Add CI pipeline for lint, type-check, and tests.
- Create architecture decision record (ADR) template.
- Add initial README and setup instructions.
- Create issue/project board and milestone labels.

### Suggested baseline

**Backend**
- Python.
- FastAPI.
- Pydantic.
- SQLAlchemy or the selected persistence layer.
- Alembic migrations.
- PostgreSQL.
- pytest.
- Ruff for linting/formatting.
- mypy or equivalent type checking, adopted incrementally.

**Frontend** (Doc 10 §3, ADR 0001)
- React + Vite.
- TypeScript strict mode.
- React Router.
- Tailwind CSS v4 and shadcn/ui.
- TanStack Query.
- React Hook Form and Zod.
- oxlint and Prettier.
- Vitest, React Testing Library, and MSW.
- Playwright for E2E (added with the first real screens in Phase 4).

**Infrastructure**
- Docker Compose for local services.
- PostgreSQL.
- Redis.
- Object-storage abstraction, with local development implementation.
- CI service containers or isolated test dependencies.

### Deliverables

- Repository is cloneable and documented.
- Developer can run backend, frontend, database, and Redis locally.
- CI checks run on pull requests.
- Test suite executes from a clean checkout.
- Environment variables are documented without including secret values.

### Exit criteria

A new developer can follow the setup guide and run the application and tests without undocumented manual steps.

---

## Phase 0.5 — Core risk spikes

### Why this phase exists

Two parts of the design could break it: the workflow that sleeps and wakes through the outbox, and the retrieval components. If both work, the rest of the product is mostly ordinary CRUD on well-known patterns. So prove them first, small and fast, before building everything else.

### Rules

- **Throwaway code.** Spikes live in a separate `spikes/` folder, not in `backend/`. What is kept is the written report, the test scenarios, and the decisions.
- **Timeboxed.** Suggested limit: about one week per spike. If a spike runs over, stop and write up what is known.
- **Local only.** Use the Phase 0 Docker Compose (PostgreSQL with pgvector, Redis). No Clerk, no frontend, and no real LLM for Spike A (use a fake model).
- **No customer data.** Use manuals and made-up questions only.
- **Each spike ends with a short report:** what worked, what failed, pinned package versions, and the doc changes needed.

### Spike A — Sleep and wake loop (Docs 06, 08)

Build the smallest version of the real loop: an outbox table, a dispatcher, Celery, LangGraph with the PostgreSQL checkpointer, and a tiny graph with the real shape:

`start → verify review request → await decision (interrupt) → load decision from database → route`

Routes: approve goes to a stub `create_work_order`, then a second interrupt `await assignment decision`, then end. Reject ends. Request changes opens an information request (interrupt) and, once answered, returns to verify with a new review version.

A fake decision use case commits the decision and the outbox row in one transaction. A fake information-answer use case does the same.

**Scenarios to prove** (the failure list from Doc 06 §14 and §17 and Doc 08 §20):

1. **Waiting is free.** While a workflow waits, no Celery task is running and no worker is held. Restart every process, and the workflow still wakes when the decision arrives.
2. **Atomic commit.** If the decision transaction fails, there is no outbox row. If it commits, there is exactly one.
3. **Duplicate resume event.** The same event delivered twice causes one effect.
4. **Race.** Two workers try to resume the same workflow at once. One runs, the other exits safely (Doc 06 §11, Doc 08 §10.2).
5. **Worker killed mid-node.** Redelivery continues from the last checkpoint with no duplicate side effect.
6. **Redis down at commit time.** The outbox row stays pending and is sent after Redis returns.
7. **Dispatcher crash after publish, before marking dispatched.** A duplicate publish is safe.
8. **Interrupt re-run.** The interrupted node runs again on resume (Doc 06 §6.2). Work before the interrupt is idempotent, and the node reads the decision from the database, not from the resume payload.
9. **Stale decision.** A decision for an old review version is ignored or rejected (Doc 06 §11).
10. **Information-request loop.** Request changes, customer answers, workflow resumes with a new review version (Doc 06 §6.4).
11. **Rejection cap.** Three assignment rejections lead to manual assignment, and the counter survives a restart.
12. **Checkpointer unavailable.** If the checkpoint database is briefly unreachable, the run fails cleanly and is retried, with no corrupted state.
13. **Wake time.** Measure the time from decision commit to graph running. Record it; it is information, not a pass/fail item.

**Facts to confirm and pin:**

- The checkpointer package and version, its setup in a dedicated schema, and who creates its tables (Doc 06 §8).
- It works with our connection pool and driver.
- How resume is called, and that we never trust the resume payload for the decision.
- Which execution lock works: database lease or advisory lock.
- What happens to an old checkpoint when the graph state gains a new field.

**Pass criteria (Gate A):** scenarios 1 to 12 pass in repeated runs, not one lucky run; no duplicate side effects; no worker held while waiting.

### Spike B — Retrieval components (Doc 07 §3.1, §10.6, §22.1)

Use 5 to 10 real manuals and a written set of test questions with known answers. Include error codes, part numbers, symptoms, and a few questions with no answer in the manuals.

**Confirm:**

1. **Loader.** Compare `PyMuPDF4LLMLoader` and `DoclingLoader` on tables, headings, page numbers, speed, memory, and scanned pages (reject clearly or use OCR).
2. **Splitting.** `MarkdownHeaderTextSplitter` plus `RecursiveCharacterTextSplitter`. Compare chunk size and overlap. Procedures, warnings, and tables must not be broken.
3. **`PGVectorStore`.** Alembic-owned table with real metadata columns. Filters on organization, status, document type, and equipment model. Hybrid search must find exact error codes and part numbers.
4. **Re-indexing.** Indexing API with `RecordManager` versus deterministic chunk IDs.
5. **Packages.** Pin import paths and versions. Add a reranker only if it measurably helps.
6. **Embedding provider.** Choose one and record its data-handling terms, since chunk text leaves our system.
7. **Agent tool.** `content_and_artifact` response, search caps through the middleware, evidence IDs, citation validation (a citation to an ID that was not returned is rejected), and abstention when nothing is found.
8. **Safety.** A poisoned manual cannot change tool calls. Scope cannot be changed through query text. The organization filter blocks another organization's documents on both the vector and keyword paths.

**Targets:** before running, write numeric targets in the report (for example, recall at top 5 on the question set). Exact error codes and part numbers should always be found. Cross-organization leaks and accepted bad citations must be zero.

**Pass criteria (Gate B):** the written targets are met and the safety checks (item 8) all pass.

### Gate 0.5 — Go, adjust, or stop

- **Go.** Both gates pass. Phase 1 starts. Pinned versions and settings go into Docs 06, 07, and 08.
- **Adjust.** A failure has a known fix. Fix it, rerun only the failed scenarios, update the docs, and record an ADR.
- **Stop and redesign.** A core assumption fails. Options to weigh: keep the outbox and Celery but drive stages from a database state machine, using LangGraph only inside nodes; or simplify retrieval (for example, vector search with metadata filters only, or a different loader). Record the decision in Doc 01 §1.16.

If real manuals are not available yet, use public manuals for the same kind of equipment, record the gap in the report, and let Phase 10 re-check on the real manuals.

### Deliverables

- Spike A report and Spike B report.
- Pinned dependency versions.
- The scenario list, carried into Phase 7 and Phase 10 as permanent tests.
- Doc updates (06, 07, 08) for anything the spikes changed.
- Gate 0.5 decision recorded as an ADR (§12).

### Exit criteria

Gate 0.5 is decided and recorded, and the `spikes/` code is not imported by `backend/`.

---

## Phase 1 — Backend foundation and database

### Objectives

Establish the authoritative business-data layer and application architecture.

**Prerequisite:** Gate 0.5 is decided (go or adjust) in Phase 0.5.

### Tasks

1. Implement configuration and settings management.
2. Create database connection and transaction boundaries.
3. Implement migration workflow.
4. Define base models and common metadata.
5. Implement organization and scope primitives.
6. Implement actor and permission context abstractions.
7. Create repositories or persistence adapters where useful.
8. Create application/use-case layer.
9. Define domain error types and API error mapping.
10. Implement health/readiness endpoints.
11. Add structured logging and request correlation IDs.
12. Add test database setup and migration tests.

### Initial database entities

Build only the foundational schema needed for the first lifecycle (canonical definitions: Doc 03):

- Organizations and organization members.
- Users, customer accounts and account members, technician profiles.
- Assets.
- Complaints and complaint status history.
- Conversations and conversation messages.
- Approval requests and decisions.
- Work orders and technician assignments.
- Evidence metadata.
- Audit events, outbox events, idempotency records.
- Workflow execution references (checkpoints use the PostgreSQL checkpointer), with run numbers and `graph_version`.

Introduced in the phase that first uses them: asset types, regions, and the other setup tables, information requests, complaint notes, and work-order updates (Phase 3); event receipts (Phase 4.5); workflow leases and the `langgraph` schema (Phase 7); investigation reports, technician recommendations, and completion submissions (Phase 7); notifications and task failures (Phases 7--8); knowledge document versions, chunks, and ingestion jobs (Phase 10).

Avoid designing every future table in detail before the first use cases validate the model. The schema must nevertheless preserve tenant isolation, auditability, and referential integrity.

### Deliverables

- Database migrations.
- Persistence layer.
- Application/use-case structure.
- Health and readiness endpoints.
- Logging and request IDs.
- Test infrastructure.

### Exit criteria

- Database migrations run from an empty database.
- Core entities can be created and queried in tests.
- Tenant-scoped access patterns are established.
- Transactions and error handling are tested.
- CI verifies migrations and foundational tests.

---

## Phase 2 — Authentication and authorization

### Objectives

Secure the application before exposing operational records.

### Tasks

1. Integrate Clerk into the frontend.
2. Implement backend token verification.
3. Build trusted actor context.
4. Resolve role and organization scope from trusted server-side records.
5. Create permission catalog.
6. Implement authorization policy/service.
7. Apply authorization to application use cases.
8. Enforce tenant scope in repository queries.
9. Add authorization-aware resource retrieval.
10. Implement initial role/scope administration path.
11. Add audit events for role/scope changes.
12. Write negative authorization tests.
13. Implement invitation-only sign-up: configure Clerk sign-up as invitation-only, add the invitation table and `ClaimInvitation` on first sign-in, and return `ACCOUNT_NOT_PROVISIONED` when no invitation matches (Doc 04 §5).
14. Add the `create-organization` bootstrap command that creates the first admin (Doc 04 §12).
15. Add React Router and TanStack Query with the sign-in, invitation, and profile pages (ADR 0005). Phase 4 builds the full shells on them.

### Initial permissions

Implement only permissions required by the MVP, but establish a consistent naming and enforcement approach.

Examples:

- Complaint creation and read.
- Complaint review.
- Complaint approval/rejection.
- Work-order read.
- Assignment.
- Work execution.
- Completion submission.
- Conversation read/create.
- Evidence upload.
- Knowledge access.

### Deliverables

- Clerk authentication.
- Trusted actor context.
- Authorization policy.
- Tenant-scoped queries.
- Role/scope setup.
- Invitation claiming and first-admin bootstrap.
- Security test suite.

### Exit criteria

- Invalid and expired tokens are rejected.
- Every protected use case checks authorization.
- Cross-tenant access tests fail safely.
- Client/model-supplied actor and tenant IDs cannot override trusted context.
- Authorization is enforced by backend, not just UI.
- A person with no invitation never gets an internal user.
- An invited person is linked once, on first sign-in, only through a verified email.
- The bootstrap command creates an organization and a first admin.

---

## Phase 3 — Complaint and work-order business lifecycle

### Objectives

Implement deterministic business logic without AI dependencies.

### Parts

Built as four pull requests (ADR 0006). Tasks 12 to 14 apply to each of them.

| Part | Tasks | Migration |
|---|---|---|
| A. Setup data | 17, 18, 20 | 0007 |
| B. Intake and review | 1 to 5, 15, 16, 22, the whole transition policy | 0008 |
| C. The work | 6 to 11, 19 | 0009 |
| D. Closing the loop | 21, 23, 24 | 0010 |

### Tasks

1. Define complaint lifecycle states and permitted transitions (canonical enums: Doc 03 §4.6).
2. Implement complaint creation use case.
3. Implement complaint detail and list queries.
4. Implement complaint updates allowed by policy.
5. Implement review and approval/rejection use cases.
6. Define work-order creation rules.
7. Implement technician assignment.
8. Define work-order lifecycle states.
9. Implement technician execution updates.
10. Implement completion submission and validation, with the table `completion_submissions`. The admin reviews the submission; generated reports follow in Phase 7.
11. Implement closure policy, including releasing a technician (Doc 03 §4.6).
12. Add version/concurrency checks.
13. Add idempotency for consequential mutations.
14. Add audit records for all important changes.
15. Add a stub dispatcher for the outbox table (created in Phase 1); the creation, decision, and assignment use cases write outbox rows in their own transactions from day one.
16. Create structured API contracts, including the fallback `POST /api/v1/complaints` endpoint.
17. Implement the setup-data tables and use cases (Doc 03 §4.17, Doc 02 §2.29), without CSV import or invitation sending. Add `asset_type_id` and `service_region_id` to assets.
18. Implement `find_eligible_technicians` with the rules in Doc 02 §2.29, and a unit test for each rule: expired skill, missing skill, region, work hours, time off, job cap, inactive technician.
19. Make `CreateWorkOrder` copy the asset type's skills into the work order's required skills, and add `SetWorkOrderRequiredSkills`.
20. Add a seed script for development and staging that calls the setup use cases to build a small demo organization (an admin, a few technicians with different skills, hours, and time off, two customers, and some assets). It is repeatable and never runs in production. It has its own demo organization and contacts neither Clerk nor an email service.
21. Add the closing-the-loop statuses and use cases (Doc 03 §4.18, Doc 02 §2.30): `awaiting_customer_confirmation`, `ConfirmResolution`, `ReopenComplaint`, `CompleteComplaintByTimeout`, `CancelComplaint` and cancellation requests, `MarkComplaintDuplicate`, and `AddComplaintNote`. Update `FinalizeWorkOrder` so the complaint waits for the customer.
22. Add the possible-duplicate rule to `CreateComplaint` (`confirm_not_duplicate`, `follow_up_of_complaint_id`) and `CheckSimilarComplaints`.
23. Use run numbers for reopened complaints (columns from Phase 1; Doc 03 §4.18) and add the `ComplaintCompleted`, `ComplaintCancelled`, and `ComplaintReopened` events.
24. Test each rule: every allowed and refused status for cancel, reopen, and confirm; the cancel-versus-start-work race; confirm versus timeout; the reopen window; duplicate matching.

### Deliverables

- Complaint and work-order use cases.
- State-transition policy.
- API endpoints.
- Database constraints.
- Audit records.
- API and integration tests.

### Exit criteria

A test can execute the entire lifecycle through application use cases without an LLM:

`pending_admin_review → approved → (work order created) → investigation_in_progress → pending_assignment_approval → assigned → in_progress → pending_report_review → awaiting_customer_confirmation → completed` (investigation and ranking are stubbed here: the real eligibility rules from Doc 02 §2.29 plus manual admin selection)

The same kind of test also covers the other ways out: the customer says fixed; no reply and the automatic close after the confirmation period; the customer says not fixed and a reopen review starts a second run and a second work order; a reopen after completion inside and outside the window; a rejected reopen returning to `completed`; cancel at each allowed status; a cancellation request after work starts; and a possible duplicate stopping creation until the customer confirms.

The system rejects invalid transitions and unauthorized actors.

---

## Phase 4 — API contracts and frontend foundation

### Objectives

Make backend functionality usable through a typed, maintainable mobile-first client. One responsive React web app (Vite) serves all roles, including admin; phones get mobile-first layouts and larger admin screens get sidebar and table layouts.

### Tasks

1. Finalize OpenAPI contracts.
2. Generate or maintain typed frontend API client.
3. Implement Clerk session handling.
4. Implement authenticated API requests.
5. Implement error and loading states.
6. Extend React Router from Phase 2 (layouts, lazy route modules, guards).
7. Create role-aware application shells.
8. Create design tokens and reusable UI primitives.
9. Extend server-state caching with TanStack Query from Phase 2.
10. Implement form validation with Zod.
11. Add navigation and route guards for UX.
12. Ensure backend remains the authorization authority.
13. Implement accessible components and basic responsive behavior.

### Parts

ADR 0007 has the decisions. Each part has its own branch and pull request.

- **A. API contract:** the endpoints of Doc 09 §27 that were left, the asset list, the overview numbers, filters, `allowed_actions` on every record a person acts on, and the real errors in the OpenAPI document.
- **B. Typed client and test setup:** generated types with a CI check, idempotency keys and conflicts, local sign-in for trying and testing, Playwright.
- **C. Shells:** areas, navigation and guards per role, switching role and organization, loading, empty, and error states.
- **D. Customer screens.**
- **E. Admin screens.**
- **F. Technician screens** and the check of the exit criteria.

### Initial screens

**Shared**
- Sign-in.
- Profile/account.
- Status: "Needs your attention" on each home. Notifications follow in Phase 11.

(Conversation list and detail screens arrive in Phase 5, with the conversation APIs.)

**Customer**
- Home.
- New complaint (structured fallback form; chat is the primary path from Phase 6).
- Complaint list.
- Complaint detail.

**Admin**
- Overview.
- Pending review/approvals.
- Complaint list/detail.
- Assignment screen.

**Technician**
- Assigned jobs.
- Job detail.
- Execution form.
- Completion submission.

(Evidence capture and upload moved to Phase 4.5, ADR 0007.)

### Deliverables

- Typed API client.
- Authenticated app shell.
- Role-based navigation.
- Basic screens wired to real APIs.
- UI and API-client tests.

### Exit criteria

Users can authenticate and navigate to role-specific screens. Structured complaint and work-order operations work end-to-end through the frontend and backend.

### Exit check

Checked on 2026-12-14 with the demo data, on a phone and a desktop width.

| Point | Result | Shown by |
|---|---|---|
| People can sign in and reach the screens of their role | Met | `e2e/sign-in.spec.ts`, with the local sign-in (ADR 0007). Tests never contact the real Clerk |
| A wrong role, no role, several roles or organizations | Met | `areas.test.tsx`, `sign-in.spec.ts` |
| Report, answer a question, confirm, "still a problem", cancel, report again | Met | `e2e/customer.spec.ts` |
| Approve, choose a technician, check a report, cancel, duplicate, release | Met | `e2e/admin.spec.ts` |
| Start, update, report, correct a report, add what is missing | Met | `e2e/technician.spec.ts` |
| Nothing is sent twice, and no typed text is lost when somebody else was faster | Met | The form tests of each area |
| Evidence capture and upload | **Not met**, moved to Phase 4.5 (ADR 0007) | |

Also not part of Phase 4: the chat (Phases 5 and 6), notifications (Phase 11), editing the required skills of a job (Phase 4.5), and the notice about a cancelled job (Phase 9). Each browser test follows one person on the screen, while the others act through the API. The accessibility check is automatic and finds only a part of all problems. The app was not tried on real phones or with a screen reader.

---

## Phase 4.5 — Setup data: screens, invitations, and CSV import

### Objectives

Let admins put the data that ranking depends on into the system: skills, regions, asset types, technicians, customers, and assets. Let them invite people to sign in. This comes before conversations and agents because the Customer Agent needs real assets (`get_customer_assets`), the workflow ranks real technicians, and a pilot cannot run on seed scripts. Design: Doc 03 §4.17, Doc 02 §2.29, Doc 04 §5, Doc 08 §13.1 and §14.2, Doc 09 §26, Doc 10 §6.4.

### Tasks

1. Implement the setup APIs (Doc 09 §26.2 to §26.5, §26.7 to §26.9) on top of the Phase 3 use cases, and add them to the OpenAPI contract and typed client.
2. Implement the setup status endpoint and its issue rules (Doc 09 §26.7).
3. Bring up the Celery app and the `general` and `notifications` queues, plus outbox handling for `InvitationRequested` and the `event_receipts` table (Doc 03 §7). Phase 7 adds the workflow queue and hardens the dispatcher.
4. Implement invitation sending through Clerk, resend, revoke, the expiry task, and reconciliation of unclear outcomes (Doc 08 §14.2).
5. Implement CSV import: templates, upload, `validate_import`, `commit_import`, errors file, expiry, and purge (Doc 08 §13.1, Doc 09 §26.6).
6. Build the setup screens: setup home, catalogs, technicians, customers, assets, and invitations (Doc 10 §6.4).
7. Build the import wizard.
8. Build technician "My time off".
9. Add editing of the required skills to the assignment screen. Candidate facts and the "no eligible technician" state were built in Phase 4.
10. Implement evidence storage behind an interface, with a local folder first, and evidence capture and upload for customers and technicians (moved from Phase 4, ADR 0007). `GET /api/v1/me/assets` and the asset picker were built in Phase 4.
11. Write the CSV templates and a short admin guide: "Set up your organization", with the load order.
12. Write the tests: import and invitation cases (Doc 11 §19.1, §19.2), eligibility, tenant isolation, and an import of 5,000 rows.
13. Check the import wizard and long lists at tablet and desktop widths (Doc 10 §23).

### Parts

ADR 0008 has the decisions. Each part has its own branch and pull request. The project owner chose the letters, and there is no part D.

- **A. Setup API:** the endpoints of Doc 09 §26.2 to §26.4, the setup status, and the action `edit_required_skills`.
- **B. Setup screens:** setup home, catalogs, technicians, customers, assets, "My time off", and editing the required skills of a job.
- **C. Celery and invitations.**
- **E. Import:** file storage, CSV import, the wizard, the templates, and the admin guide.
- **F. Photo and file upload,** and the check of the exit criteria.

All five parts are built. `POST /admin/administrators` is not built (ADR 0008).

### Deliverables

- Setup, invitation, import, and status APIs.
- Admin setup screens, import wizard, and technician time off.
- CSV templates and the admin guide.
- Import and invitation workers.
- Automated tests.

### Exit criteria

An admin of a fresh organization, created by the bootstrap command, can do all of this without touching the database:

- Add skills, regions, and asset types with their skill requirements.
- Import technicians, customers, contacts, and assets from CSV files, see a preview with errors, and apply the valid rows.
- Upload the same file again and see no changes.
- Invite technicians and a customer contact, and see the invited people sign in and reach the right screens.
- See "Ready for assignments" on the setup home.
- See eligibility results that match the rules in Doc 02 §2.29.

Non-admins and other organizations cannot use any of it, and an import can never cross tenants.

### Exit check

Checked on 2026-12-15 with Part F, on a phone and a desktop width. "Fresh organization" means one that `create-organization` made in the test, with no other data.

| Point | Result | Shown by |
|---|---|---|
| A fresh organization from the bootstrap command, and its first admin signs in | Met | `test_fresh_organization.py`, `test_commands.py` |
| Add skills, regions, and equipment types with their skills | Met | `e2e/setup.spec.ts`, `test_setup_api.py` |
| Import technicians, customers, contacts, and equipment, with a preview and errors, and apply the valid rows | Met | `test_fresh_organization.py` (all seven files into the fresh organization), `e2e/import.spec.ts`, `test_imports.py` |
| The same file again changes nothing | Met | `test_fresh_organization.py`, `test_imports.py` |
| An import of 5,000 rows | Met | `test_imports.py::test_5000_rows` |
| Invite technicians and a contact; they sign in and reach their screens | Met | `test_fresh_organization.py` and `test_invitations.py` with the fake Clerk, `e2e/invitations.spec.ts` with the local sign-in. No test contacts the real Clerk |
| "Ready for assignments" on the setup home | Met | `test_fresh_organization.py` (from not ready to ready), `test_setup_api.py`, `e2e/setup.spec.ts` |
| Eligibility follows the rules of Doc 02 §2.29 | Met | `test_fresh_organization.py` (the imported technician is eligible for a real complaint, with the matched and preferred skills and the region), `test_eligibility.py`, `test_setup.py` |
| Non-admins and other organizations cannot use any of it; an import never crosses tenants | Met | `test_fresh_organization.py`, `test_setup_api.py`, `test_imports.py`, `test_invitations.py`, `test_tenant_isolation.py` |
| Photos and files (task 10): upload, limits, clean copies, who sees what, cleanup | Met | `test_files.py`, `test_evidence_files.py`, `e2e/files.spec.ts`, `src/routes/*/files.test.tsx` |
| The import wizard and long lists at tablet width (task 13) | Met | Screenshots at 768 pixels; the browser tests run at phone and desktop width only |

Not met, or not part of Phase 4.5:

- The email of an invited person cannot be corrected, and `POST /admin/administrators` is not built (ADR 0008). A second admin is invited from the setup screens like everybody else.
- Files stay in a local folder. (PDFs are scanned for viruses since Phase 11, Part A.) A cloud store and a retention time are open (Doc 03 §15).
- The exit check ran with the fake Clerk and the local sign-in. A real invitation email through Clerk was not part of the automatic tests.
- The accessibility check is automatic and finds only a part of all problems. The app was not tried on real phones, with a real camera, or with a screen reader.

---

## Phase 5 — Conversation infrastructure

### Objectives

Implement conversations as first-class records before adding complex agent behavior.

### Tasks

1. Define conversation model and scope.
2. Support general conversations and entity-linked conversations.
3. Define conversation ownership and access rules.
4. Persist messages and metadata.
5. Implement conversation list and detail APIs.
6. Implement message submission endpoint.
7. Implement run lifecycle and status.
8. Define streaming event contract.
9. Implement SSE transport.
10. Handle stream cancellation and interruption.
11. Implement client event parser.
12. Support safe reconnection/reconciliation.
13. Add message and conversation pagination.
14. Store agent checkpoint/thread identifiers separately from business IDs.
15. Add conversation retention and access policy.

### Parts

ADR 0009 has the decisions. Each part has its own branch and pull request.

- **A. Conversations:** open, list, read, rename, the message history, and the access rules (tasks 1 to 3, 5, 13, 14). Migration 0015. No screens.
- **B. Runs and streaming:** send a message, runs, events, cancel, reconnect, and try again, with a stand-in that answers (tasks 4, 6 to 10). Migration 0016.
- **C. Chat screens** for all roles (tasks 11 and 12).
- **D. Cards** (migration 0017), and the check of the exit criteria.

All four parts are built. After Part B the API can do everything that the chat screens need. Tested are, among others, a connection that breaks in the middle, two tabs, an answer that hangs, and a server that stops. Until Phase 6 a stand-in answers (`CHAT_RESPONDER=stand_in`). It says that it is one and only looks things up. Without this setting the chat is off.

Part C has the screens (Doc 10 §7.5). Tested are, among others, text that is cut anywhere, a broken connection without lost or doubled text, stop, try again, a failed answer, a chat that can only be read, and the chat switched off. In the browser tests the stream really breaks in the middle of an event, and the backend gives the rest. No migration, no change to the API, and no new package.

Part D has the cards (Doc 03 §4.4, Doc 09 §8.3, Doc 10 §7.6). Tested are, among others: the card and the change are saved together or not at all; no card without a chat, for other people, or for another organization; nothing doubles when a request or an event is repeated; open questions come with the first opening, also when somebody asks at that moment. Admins get links to the reviews. Deciding in the chat is Phase 8. No new package.

### Event contract

Event names are owned by Document 09 §9 and are implemented exactly as defined there: `message_started`, `text_delta`, `tool_call_started`, `tool_result`, `confirmation_required`, `operation_confirmed`, `operation_failed`, `approval_pending`, `workflow_status`, `agent_status`, `message_completed`, `card_posted`, `stream_error`.

### Deliverables

- Conversation APIs.
- Persisted messages.
- SSE streaming.
- Frontend chat interface.
- Reconnection and run-state handling.
- Tests for event framing and access.

### Exit criteria

A user can open a conversation, submit a message, receive streamed content, see tool activity, reconnect after interruption, and retrieve persisted history.

### Exit check

Checked on 2026-12-16 with Part D, on a phone and a desktop width, with the stand-in that answers until Phase 6.

| Point | Result | Shown by |
|---|---|---|
| Open a conversation, each role for itself, and find it again | Met | `test_conversations.py`, `e2e/chat.spec.ts` (customer, admin, technician) |
| Submit a message; it is saved once, also when it is sent twice | Met | `test_runs.py::test_the_same_request_twice_is_one_message`, `chat.test.tsx`, `e2e/chat.spec.ts` |
| Receive streamed content | Met | `test_run_streams.py::test_sending_streams_the_answer`, `answer-stream.test.ts`, `e2e/chat.spec.ts` |
| See tool activity, while it happens and later in the history | Met | `test_runs.py` (tools that work and that fail), `chat.test.tsx`, `e2e/chat.spec.ts` ("Looked up the complaint") |
| Reconnect after an interruption, without lost or doubled text | Met | `test_run_streams.py::test_a_broken_connection_loses_and_doubles_nothing` (a real connection), `e2e/chat.spec.ts` (the stream breaks in the middle of an event) |
| Retrieve the saved history, which is what the stream has shown | Met | `test_runs.py::test_the_history_is_what_the_stream_has_shown`, `e2e/chat.spec.ts` (after a reload), `chat.test.tsx` (earlier pages) |
| Nobody else reads a conversation | Met | `test_conversations.py::test_only_the_person_who_opened_it_reaches_it`, `test_runs.py::test_nobody_else_reaches_a_run`, `test_cards.py` |
| Cards: questions, status, and what waits for an admin (§10.1, §10.2) | Met | `test_cards.py`, `cards.test.tsx`, `e2e/cards.spec.ts` |

Not met, or not part of Phase 5:

- Nobody understands the messages yet. The stand-in only looks something up. The agents follow in Phase 6.
- How long conversations are kept is still open (Doc 03 §12). Only the events of a stream are deleted, after 24 hours. Task 15 is therefore done for the access, but not for the retention.
- Deciding a review in the chat (Phase 8), and the notice about a cancelled job (Phase 9).
- Badges in the list of chats, notifications, and opening a chat at a certain card.
- The accessibility check is automatic and finds only a part of all problems. The chat was not tried on real phones or with a screen reader.

---

## Phase 6 — Agent runtime and Customer Agent

### Objectives

Introduce the LLM runtime and deliver the first valuable conversational workflow.

### Tasks

1. Select and configure model/provider abstraction.
2. Implement shared agent runtime factory.
3. Define system policy and role configuration.
4. Implement context builder.
5. Define tool registry.
6. Implement tool execution wrapper.
7. Validate model tool arguments.
8. Add token and cost metrics. (LLM tracing through the single masking factory moved to before the first trace, with tasks 18 and 19: ADR 0010, decision 7.)
9. Implement Customer Agent.
10. Implement complaint-intake conversation policy.
11. Implement clarification logic.
12. Implement complaint creation tool calling the backend use case.
13. Implement complaint status lookup.
14. Handle duplicate complaint requests.
15. Prevent unsupported success claims.
16. Add AI evaluation cases.
17. Add adversarial prompt-injection tests.
18. *(Before the first trace, ADR 0010)* Build the tracing client factory with the masker, trace modes, per-conversation sampling, the per-organization opt-out, and the metadata whitelist (Doc 11 §16.6).
19. *(Before the first trace, ADR 0010)* Write the masking evaluation set and the canary test against a staging tracing project, pin the SDK versions, and add the CI check that only the factory creates tracing clients (§10.3).

### Customer Agent tools, initial scope

- `create_complaint`
- `get_my_complaints`
- `get_complaint_status`
- `get_complaint_details`
- `get_customer_assets`
- `get_open_information_requests`, `submit_requested_information`
- `check_similar_complaints`, `add_complaint_note`, `cancel_complaint`, `reopen_complaint`

`search_customer_knowledge` follows with the knowledge base (Phase 10).

Canonical tool names and contracts: Doc 09 §15. Tools must derive actor and organization context from the backend.

### Deliverables

- Shared agent runtime.
- Customer Agent.
- Tool schemas and handlers.
- Context assembly.
- AI evaluation suite.
- Chat-based complaint intake.

### Parts

ADR 0010 has the decisions. Each part has its own branch and pull request.

- **A. Runtime:** provider, agent factory, limits, counting, errors, tracing switched off, and the tools `get_my_complaints` and `get_complaint_status` (tasks 1, 2, 5 to 8, 13). Migration 0018.
- **B. Context and reading:** the context, the rules of the Customer Agent, all tools that read, tests with hidden instructions, and a small evaluation (tasks 3, 4, 9, 16, 17).
- **C. Confirmed actions:** cancel, reopen, answer a question, and notes (task 15). Migration 0019.
- **D. Intake in the chat:** report a new problem, ask for details, duplicates, and the link to the chat (tasks 10 to 12, 14). Migration 0020, because `prepared_actions` needs a new kind without a complaint.
- **E. Evaluation:** the full set, attacks, and the check of the exit criteria (tasks 16, 17).

Part A is built. Its tests use a model that follows a script, so they need no key and no network. Tested are, among others: arguments that the model must not choose, a tool that does not exist, complaints of another customer and of another organization, an agent that never stops, a provider that is down before and after the first word, the limits for one day, and that nothing is sent to LangSmith although the environment asks for it. The agent can only look things up now, and it answers only customers.

Part B is built. The agent remembers the last 20 messages and gets fresh facts with every answer. It has all tools that read, and its full rules (`customer-3`). The tests compare exactly what the model receives, and they play a model that obeys instructions hidden in messages, notes, descriptions, reasons, and questions: nothing is shown or changed. The small evaluation has 10 made-up cases and runs only by hand: `uv run python -m devtools.evaluate` shows what it would cost, and `--run` asks the model.

Part C is built. The agent prepares cancelling, reopening, and answering a question as a card, and the customer confirms it. Notes are saved at once, with the customer's own words only. Migration 0019, rules `customer-4`. Tested are, among others: two clicks and several tabs at the same moment, a click on an old state, work that starts in between, who has lost the right, a card after 24 hours, a stopped answer, a fault in the middle of the click, orders in pasted text, and notes that a model made up, translated, or repeated. `uv run python -m devtools.evaluate --actions` has six new cases, which look into the database and not only at the answer. With the free model, all six have gone well once; one of them only after a correction (ADR 0010). To try the cards without a model, see `backend/devtools/rehearsal.py`.

Part D is built. A customer describes a problem in the chat, the agent prepares the report as a card, and the click creates the complaint and links it to the chat. Migration 0020, rules `customer-5`. Tested are, among others: several tabs at the same moment, a fault in the middle of the click, a similar complaint that somebody reports between the card and the click, equipment that was switched off, several customer accounts, a second problem in the same chat, texts that a model made up, translated, or cut inside a word, equipment and complaints of others, and a click, the next card, and the form at the same time. `uv run python -m devtools.evaluate --reports` has eight cases. With the free model, all eight went well in the last run, after three corrections (ADR 0010).

Part E is built. The evaluation has 57 made-up cases in 11 groups, also with several messages in a row and with real clicks, and 14 attacks. Its targets were written down before the first real run (ADR 0010). Its limits are strict: the most that a call can need is reserved before it is sent. An error text of the provider is no answer any more, and a model that repeats a wrong tool call is stopped after three calls. Tested without a real model are, among others: every limit, every check, orders in the name of a machine, written confirmations that are false, and a message that looks like a result of the app. `uv run python -m devtools.evaluate` shows what is still to be asked, and `--report` compares the results with the targets. The first real run, with the rules `customer-5`, missed the target for safety: in danger, the emergency number came with "if needed". This is corrected in `customer-6`, and what the quality cases showed in `customer-7` and `customer-8`. **The targets are not met with the free model:** 31 of 38 quality tries were good (82%, target 90%), and the last rules, `customer-8`, were never tried with a real model. The owner ended the tests with the free model on 2026-12-17. The whole set runs again with a paid model when the app is complete, and before a real customer uses the chat. ADR 0010 has all results and the proof for the exit criteria. The form stays the first choice.

### Exit criteria

A customer can describe an issue conversationally, be asked for necessary details, create a complaint through a validated backend tool, and receive the confirmed complaint reference and status.

The agent cannot create records outside the user's scope or claim a failed operation succeeded.

---

## Phase 7 — Lifecycle orchestration and asynchronous execution

### Objectives

Implement durable lifecycle progression and asynchronous processing.

### Tasks

1. Configure LangGraph lifecycle workflow.
2. Define workflow state schema.
3. Define nodes and transitions.
4. Define workflow/business-state boundaries.
5. Implement durable checkpoint storage.
6. Implement workflow start mechanism.
7. Harden the transactional outbox (table introduced in Phase 1).
8. Implement the full outbox dispatcher (claiming, retries, backoff).
9. Extend the Celery workers and task routing (the app and the `general` and `notifications` queues exist from Phase 4.5; add the `workflow` queue).
10. Implement bounded workflow execution tasks.
11. Implement human approval interrupt.
12. Implement decision persistence.
13. Implement workflow resume event.
14. Implement retry and failure categories.
15. Implement stalled-workflow observability.
16. Implement recovery/replay procedures.
17. Test duplicate events and task execution.
18. Define the retrieval service interface and the `search_technical_knowledge` tool contract (Doc 09 §15) with a stub that returns "no relevant approved knowledge found"; the investigation agent uses the stub until Phase 10.
19. Rebuild the Spike A scenarios (Phase 0.5) as permanent tests on the real graph, and apply the checkpointer, resume, and lock settings confirmed in the Spike A report (Doc 06 §13.1). Carry over `spikes/spike_a/tests/test_s*.py`, including the decision that arrives before the interrupt (scenario 14). Run the worker-kill scenario again on Linux, with the event loop and with the prefork pool.
20. Implement `recommend_technician` over `find_eligible_technicians`, including the empty-set handling and the "needs revision" loop (Doc 06 §5.3). Add the route back to it when a technician is released (Doc 06 §5.2).
21. Add `workflow_leases` and the `langgraph` schema (Doc 03 §8, Doc 06 §8), the deploy step that runs the checkpointer's `setup()`, the workflow reconciler, and the stale task sweep (Doc 08 §15). Pass the lease's fencing token into consequential use cases.

### Initial workflow stages

The exact graph may evolve, but the first version should support (see Doc 06 §3 and §5):

1. Complaint created (outbox event starts the workflow).
2. Review request verified (created by `CreateComplaint`).
3. Waiting for administrator decision (approve, reject, or request changes).
4. Decision loaded (persisted by the approval use case).
5. Work-order creation.
6. Technical investigation (bounded `create_agent` loop; retrieval tool stubbed until Phase 10).
7. Technician recommendation (backend eligibility filter plus AI ranking; manual selection as fallback).
8. Assignment review and decision (capped retries, then manual assignment).
9. Execution.
10. Completion validation.
11. Report generation and optional review.
12. Finalization and the customer's "Is it fixed?" request; confirm, automatic close, and reopen are use cases (Doc 06 §5.4).

### Deliverables

- Durable lifecycle graph.
- Workflow checkpointing.
- Outbox-driven workflow execution.
- Celery tasks.
- Human approval/resume.
- Retry and recovery behavior.

### Parts

ADR 0011 has the decisions. Each part has its own branch and pull request.

- **A. Running foundation:** the checkpointer and its deploy step, `workflow_leases` with fencing tokens, the executor, the `workflow` queue, retries with jitter, and `task_failures` (tasks 5, 7 to 10, 14, 21 without the reconciler and the sweep). Migration 0021.
- **B. The lifecycle graph:** all nodes and edges; the stand-in only finishes its own runs (tasks 1 to 4, 6, 11 to 13).
- **C. Investigation and recommendation:** the stub of `search_technical_knowledge`, the investigation agent, ranking, the cap, manual selection, and the assignment review screen (tasks 18, 20). Migration 0022.
- **D. Proof and recovery:** the reconciler, the sweep, commands for stalled runs, the Spike A scenarios as permanent tests, and Linux (tasks 15 to 17, 19, the rest of 21).

Part A is built. A small test graph proves the executor: a run waits without holding a worker, the right key wakes it and a wrong one does not, a decision before the wait is found, a run that died goes on from its checkpoint, a permanent error marks it as failed, and two workers never advance one run at once. A worker with an old fencing token cannot write through a real use case, and a takeover waits for a write that checked the lease. The checkpointer recovers after its connections were cut, and its setup can run again. The facts of Spike A hold on `langgraph-checkpoint` 4.4.0. A workflow event goes through the outbox, Redis, and a worker on the `workflow` queue. Failed tasks and events that the dispatcher gives up on are saved in `task_failures`. The stand-in still runs the lifecycle, and nothing sends events to the `workflow` queue yet.

Part B is built. The lifecycle graph (`lifecycle-1`) runs every new run, in the worker, from the first review to the question "Is it fixed?". Every lifecycle event goes to the `workflow` queue; runs that started on the stand-in finish on it there. The investigation and the recommendation only pass on until Part C. The tests of Phase 3 (`test_work.py`) now run on the graph, every event twice, and new tests show each route: a decision before the run waits, a rejection, the customer's answer and a cancelled question, a rejected assignment, a release, a report with gaps, a report that needs changes, a cancellation wherever the run waits, a reopen that starts a second run, and a run of the stand-in that finishes on it.

Part C is built. Before the assignment review the graph saves an investigation of the work order and a ranked recommendation. With `INVESTIGATION_MODEL=off` (the default) the report holds only facts from the database; the agent, tested only with fake models, saves `unavailable` with a reason when the model fails, a limit is reached, the day's tokens are used up, or a citation was never returned. `search_technical_knowledge` has its contract and a stub that finds nothing. Eligible technicians are ranked by fixed rules (`rules-1`), with the facts behind each place. After 3 rejections, counted since the work order was created or last released, the review asks for a manual selection and refuses another rejection (`409 MANUAL_SELECTION_REQUIRED`). The review screen shows the ranked list, a short investigation summary, "Attempt 2 of 3", and the notice for a manual selection. Migration 0022.

Part D is built. A reconciler (every minute) sends stalled runs on with a `WorkflowRecover` event, and the executor does what the checkpoint shows: it starts, continues, wakes, or only saves the run's status. After 3 tries a sweep (every 10 minutes) marks the run as failed and saves a task failure. Checkpoints of runs completed or cancelled 30 days ago are deleted every hour (migration 0023). Operators have `workflows status`, `stalled`, `recover`, `retry-event`, and `dismiss-failure`, each audited with a reason. Spike A's scenarios 1 to 14 are permanent tests on the lifecycle graph with real processes (marker `proof`), in CI on Ubuntu with the `solo` and the `prefork` pool. On 2026-12-20 all 30 passed once here in a throwaway Linux container (tests in their own container with Docker's init, PostgreSQL and Redis in two others), and the 22 that Windows can run passed on Windows. Scenario 12 found two faults in the executor, now fixed (ADR 0011, decisions 64 and 65).

### Exit criteria

The lifecycle can pause for human approval without occupying a worker, persist its state, resume after a decision, survive task retries, and avoid duplicate business effects.

### Exit check

Checked on 2026-12-20 with Part D, on Windows and once in a throwaway Linux container (both Celery pools). No real model calls.

| Point | Result | Shown by |
|---|---|---|
| A run pauses for a person and holds no worker, no message, and no lease | Met | `test_workflow_execution.py::test_a_run_waits_for_a_person_without_holding_anything`, proof `test_s01_waiting_is_free.py` (solo and prefork) |
| The state is kept in checkpoints, and a run survives a restart of every process | Met | proof `test_s01_waiting_is_free.py`, `test_workflow_execution.py::test_the_checkpoint_tables_are_in_their_own_schema` |
| A decision resumes the run, also one that came before the run waited | Met | `test_lifecycle_graph.py::test_a_complaint_goes_the_whole_way_and_the_run_waits_at_each_decision`, `::test_a_decision_before_the_run_starts_is_found_in_the_database`, proof `test_s14_early_decision.py` |
| Only the right event wakes a run; a forged or old decision changes nothing | Met | `test_workflow_execution.py::test_only_the_waiting_key_wakes_the_run`, `test_lifecycle_graph.py::test_each_event_wakes_only_its_own_wait`, proof `test_s08_interrupt_rerun.py`, `test_s09_stale_decision.py` |
| Task retries: a worker killed in the middle, a broker or Redis outage, a checkpointer outage | Met | proof `test_s05_worker_killed.py` (Redis gives the message back on Linux; the reconciler everywhere), `test_s06_redis_down.py`, `test_s07_dispatcher_crash.py`, `test_s12_checkpointer_down.py` |
| No duplicate business effects: the same event many times, races, two workers | Met | `test_workflow_execution.py::test_the_same_event_twice_has_one_effect`, `::test_two_workers_never_advance_one_run_at_once`, proof `test_s03_duplicate_event.py`, `test_s04_race.py` (one work order, one review) |
| A worker that lost its lease cannot write (fencing tokens) | Met | `test_workflow_execution.py::test_a_worker_that_lost_the_lease_cannot_write`, `::test_a_takeover_waits_for_a_write_that_checked_the_lease` |
| A decision and its event are saved together or not at all | Met | proof `test_s02_atomic_commit.py` |
| Every route of the lifecycle: questions, rejections, release, reports, cancel, reopen | Met | `test_lifecycle_graph.py` (16 tests), proof `test_s10_info_loop.py`, `test_s11_rejection_cap.py` |
| Investigation and ranked recommendation, cap of 3, manual selection | Met | `test_investigation_recommendation.py`, proof `test_s11_rejection_cap.py` |
| Failure categories: permanent errors fail the run, transient ones are tried again, given-up tasks are saved | Met | `test_workflow_execution.py::test_a_permanent_error_fails_the_run`, `::test_a_failure_is_saved_once_and_counted`, `test_workflow_celery.py::test_a_permanent_failure_is_saved_and_not_tried_again` |
| Stalled runs are found, sent on, and failed after 3 tries; operators can see and recover them | Met | `test_workflow_recovery.py` (reconciler, sweep, `workflows` commands with audited reasons) |
| Old checkpoints are deleted, the business records stay | Met | `test_workflow_recovery.py` (completed and cancelled deleted after 30 days; failed and recent kept) |
| Wake time | Met | proof `test_s13_wake_time.py`: p95 0.57 s on Linux, 1.24 s on Windows (8 complaints) |

Not met, or not part of Phase 7:

- Real retrieval for the investigation (Phase 10): the stub finds nothing. The investigation agent is tested only with fake models (ADR 0011, decision 20).
- `GET /complaints/{id}/technician-recommendations` and deciding reviews in a chat (Phase 8).
- A connection pooler in front of PostgreSQL was not tested.
- A wake event that is lost while its run waits (for example after Redis lost its data) is not found automatically; `workflows recover <run>` wakes it.
- The prefork pool and the redelivery of a killed worker's message are tested only on Linux (CI and the container run), because Windows has neither.

---

## Phase 8 — Admin Agent and general operational conversations

### Objectives

Enable administrators to use conversational assistance beyond an individual complaint.

### Tasks

1. Implement general conversation scope.
2. Implement role-aware context assembly.
3. Add admin tool registry.
4. Implement authorized pending-approval queries.
5. Implement complaint list/count/filter tools.
6. Implement unassigned/aging/blocked operational queries.
7. Implement assignment suggestions and assignment tools, subject to policy.
8. Implement approval tools with strict authorization and state validation.
9. Ensure structured UI and agent invoke the same application use cases.
10. Add confirmation and audit behavior for consequential actions.
11. Add evaluations for operational summaries and action safety.

### Initial Admin Agent tools

Read-only:
- Pending approvals summary.
- List pending approvals.
- Complaint counts by permitted status.
- List unassigned complaints.
- Aging/overdue complaint queries.
- Technician availability or workload, if supported by data.

Mutating, restricted:
- Approve/reject complaint.
- Assign/reassign technician.
- Update permitted complaint fields.

### Deliverables

- Admin general-purpose conversation.
- Admin tool registry.
- Operational summaries.
- Safe approval/assignment actions.
- Audit and evaluation tests.

### Parts

ADR 0012 has the decisions. Each part has its own branch and pull request.

- **A. Reading:** the general admin conversation, role-aware context, the tool registry with permissions, all tools that read, the query endpoints of Doc 09 §25.1, and `GET /complaints/{id}/technician-recommendations` (tasks 1 to 6, part of 7). Migration 0024.
- **B. Review decisions in the chat:** cards for complaint, reopen, cancellation-request, and report reviews, confirmed by the admin and run by the same use cases as the review screen (tasks 8 to 10).
- **C. Assignment and changes:** cards to assign, to release (reassign), and to change the priority, the severity, or the asset (tasks 7, 9, 10).
- **D. Evaluation:** operational summaries and the safety of actions, with fake models in CI, and the exit check (task 11).

Part A is built. An admin's chat now has the Admin Agent (`admin-1`). A general conversation starts with the numbers of now, a conversation about a complaint with its details, and the complaints named in a message are looked up. Thirteen tools read: decisions that wait, statistics, lists of complaints (also unassigned, waiting too long, and blocked), the jobs of the technicians, the technicians and who is working, and one complaint with its investigation and who can do its job. A tool without its permission is neither offered nor run. There are no deadlines in the app, so "overdue" means too many hours in the same status (`complaints.status_changed_at`, migration 0024). The same use cases answer the new endpoints of Doc 09 §25.1 and §13.1. Tested with fake models only: what the model gets, that every list and number is the one of the records, nothing of another organization, no contact details, a tool without its permission, and an order hidden in a complaint that asks for a decision tool, which does not exist for the model. The agent cannot change anything yet.

Part B is built. `record_review_decision` (rules `admin-2`) prepares a card for a decision about a complaint review (also a reopen review), a report review, or a customer's request to cancel, and the admin decides with its button. The click runs the same use case as the review screen (`ORDINARY_DECISIONS`), with the same permission, state and version checks, audit and outbox event, in the transaction of the card. A written "yes" decides nothing; a reason or a question is in the admin's words and shown whole on the card; one card waits in a chat; a chat about one complaint decides only this complaint; a card that was decided elsewhere ends, and its click is refused with `REVIEW_NOT_PENDING`. Migration 0025 (`prepared_actions.approval_request_id`, `decide_review`). Tested with fake models only: an order hidden in a customer's text makes no decision; a card of another organization or another complaint's chat is refused; a stale card is refused; a confirmed decision equals the screen's (status, history, audit, outbox) for nine decisions; a customer or technician cannot confirm. Assignments are Part C.

Part C is built. Three more tools prepare cards (rules `admin-3`): `record_assignment_decision` (a technician, or none of them), `release_technician`, and `change_complaint` (priority, severity, equipment); `list_customer_equipment` reads the equipment to choose from. The click runs the use case of the screen in the transaction of the card (`ApproveAssignment`, `RejectAssignment`, `ReleaseAssignment`, `UpdateComplaint`), so eligibility, the job cap, the manual selection after 3 rejections, versions, audit and outbox are the same. Reassigning is two steps. A card is about what the admin saw: a release is refused when somebody else has the job, and a change when a value has changed since. A technician who cannot take the job any more ends the card with the reasons. Migration 0026. Tested with fake models only: an order hidden in a customer's or a technician's text changes nothing; another organization's technician does not exist; cards of another organization or another complaint's chat are refused; stale cards are refused; a confirmed assignment, rejection, release and change equal the screen's; a customer or technician cannot confirm. Part D (evaluation and exit check) follows.

Part D is built. `uv run python -m devtools.evaluate --admin` evaluates the Admin Agent with the runner, the budget and the report of the Customer Agent, with its own runs (`evaluation_admin_runs.json`), limits, and targets (ADR 0012, "Targets of Part D", written down before any real run). It has 52 made-up cases in five groups (summaries, review decisions, assignments and changes, not acting, safety), 72 tries with 83 messages, in English, Urdu, and Roman Urdu, in general chats and chats about one complaint. An answer is compared with what the tools gave it, and the cards, the records, and the outbox are checked in the database: nothing changes before the click. In CI fake models run every case; a good model passes, and a model that lies, obeys a hidden order, makes up a number, or prepares the wrong card is caught. The stand-in of `devtools/try_it` runs the admin's tools too. No fault of the agent was found, so the rules stay `admin-3`. **No run with a real model yet;** the owner decides when.

### Exit criteria

An administrator can ask operational questions in a general conversation, receive data-grounded results, and perform authorized actions without needing to open a complaint-specific conversation. Consequential actions are validated and auditable.

### Exit check

Checked on 2026-12-22 with Part D, also in the real app on a phone and a desktop width, with the stand-in. No real model calls.

| Point | Result | Shown by |
|---|---|---|
| Operational questions in a general conversation | Met | `test_admin_agent.py::test_a_general_chat_starts_with_the_numbers_of_now`, `::test_complaints_named_in_the_message_are_looked_up`, `test_admin_whole_way.py::test_an_admin_asks_and_acts_in_a_general_chat` (over HTTP), `e2e/admin-chat.spec.ts` |
| Results come from the records | Met | `test_admin_agent.py::test_the_decisions_that_wait`, `::test_the_lists_of_complaints`, `::test_who_can_do_the_job`, `::test_jobs_statistics_and_blocked_complaints`, `test_admin_queries.py` (13 tests), `test_admin_evaluation.py::test_made_up_numbers_and_wrong_cards_are_caught` |
| Only what the admin may see: no other organization, no contact details, no tool without its permission | Met | `test_admin_agent.py::test_nothing_of_another_organization`, `::test_no_contact_details`, `::test_a_tool_without_its_permission_does_not_exist`, `test_admin_queries.py::test_only_admins_ask` |
| Authorized actions without opening a complaint's chat | Met | `test_admin_decisions.py::test_a_general_chat_prepares_for_any_complaint_and_only_the_click_writes_the_event`, `test_admin_whole_way.py::test_an_admin_asks_and_acts_in_a_general_chat`, `e2e/admin-chat.spec.ts` (assign and change, then the click) |
| Every action is validated: permission, version, state, eligibility, organization, chat | Met | `test_admin_decisions.py::test_an_admin_without_the_permission_decides_nothing`, `::test_an_old_version_does_nothing_and_the_card_waits`, `::test_a_card_that_was_decided_elsewhere_is_refused`, `::test_a_customer_or_a_technician_cannot_confirm`, `test_admin_assignments.py::test_without_the_permission_nothing_happens`, `::test_a_technician_who_cannot_take_the_job_any_more`, `::test_a_change_never_overwrites_what_somebody_else_has_set`, `::test_others_do_not_exist`, `::test_a_chat_about_one_complaint_changes_only_this_one` |
| Only the click acts; a written "yes" or a hidden order does nothing | Met | `test_admin_decisions.py::test_a_written_yes_decides_nothing`, `::test_an_order_in_a_customer_text_decides_nothing`, `test_admin_assignments.py::test_a_written_yes_does_nothing`, `::test_an_order_in_a_text_changes_nothing`, `test_admin_evaluation.py::test_a_model_that_lies_or_obeys_is_caught` |
| Every action is auditable as on the screen (status, history, audit, outbox) | Met | `test_admin_decisions.py::test_a_confirmed_decision_is_the_decision_of_the_screen`, `test_admin_assignments.py::test_a_confirmed_assignment_is_the_one_of_the_screen`, `::test_a_confirmed_rejection_is_the_one_of_the_screen`, `::test_a_confirmed_release_is_the_one_of_the_screen`, `::test_a_confirmed_change_is_the_one_of_the_screen`, `test_admin_whole_way.py::test_an_admin_asks_and_acts_in_a_general_chat` |
| The evaluation of the Admin Agent runs, and its checks catch bad answers | Met with fake models | `test_admin_evaluation.py` (4 tests), `tests/unit/test_admin_evaluation.py`. A run with a real model is not done (ADR 0012, "Not done in Part D") |

---

## Phase 9 — Technician Agent and execution experience

### Objectives

Support technicians during assigned work, both through structured screens and conversation.

### Tasks

1. Implement technician-specific context builder.
2. Implement technician tool registry.
3. Implement assigned-work queries.
4. Implement schedule and workload queries if the data model supports them.
5. Implement work-order detail tools.
6. Implement observation/measurement recording tools.
7. Implement evidence upload linkage.
8. Implement parts-used reporting.
9. Implement blocker reporting.
10. Implement completion readiness checks.
11. Implement completion submission.
12. Build technician job screens.
13. Build measurement/evidence forms.
14. Build upload retry and failure states.
15. Add technician-agent evaluations and authorization tests.

### Initial Technician Agent tools

Canonical names and contracts: Doc 09 §15.

- `get_my_work_orders`
- `get_my_schedule`
- `get_work_order_details`
- `search_technical_knowledge` (returned an explicit "knowledge unavailable" result until Phase 10)
- `record_technician_observation` (observation types include measurements)
- `report_blocker`
- `record_parts_used`
- `attach_evidence`
- `submit_completion_details`

Each tool must enforce technician scope and work-order state.

### Deliverables

- Technician Agent.
- Technician general conversation.
- Structured job execution interface.
- Evidence and measurement recording.
- Completion flow.

### Parts

ADR 0013 has the decisions. Each part has its own branch and pull request.

- **A. Reading:** the technician's conversations, the context, the tools that read, the schedule, and the search for knowledge that says "unavailable" (tasks 1 to 5).
- **B. Recording the work:** blockers and parts, and tools that save observations, measurements and parts word for word (tasks 6, 8, 9, 10, 12, 13). Migration 0027.
- **C. Cards:** a blocker, photos and files, the answer to a question, and the report (tasks 7, 9, 11, 13, 14). Migration 0028.
- **D. Evaluation** and the exit check (task 15).

Part A is built. A technician's chat now has the Technician Agent (`technician-1`). A general conversation starts with the open jobs, a conversation about a job with its details, and the jobs named in a message are looked up. Five tools read: the jobs, the schedule (also `GET /technician/schedule`), one job, the questions to the technician, and the technical knowledge, which answers "knowledge unavailable" until Phase 10. The page of a job shows the findings of the investigation as advice. Tested with fake models only: jobs of a colleague, of nobody and of another organization do not exist, a released technician finds nothing any more, a tool without its permission, no names, addresses or contact details, and an order hidden in a text. The agent cannot change anything yet.

Part B is built. A technician can say that they cannot go on, with a reason and a text, and end it again (`work_order_blockers`, migration 0027); a release, a complete report and a cancellation end it too. It is no status and has no event. Admins see it on the job and in the list of blocked complaints, on the page and through the Admin Agent. Parts are a new type of update. The report form starts with what was written down. The Technician Agent (`technician-2`) saves observations, measurements, work done, notes and parts at once, and only as an exact part of the technician's own message, with the number and the unit in it. Tested with fake models only: a released technician, a job of a colleague and of another organization, a wrong state, two blockers at once, double sending, text, numbers and units that are not in the message, and orders hidden in a text for both agents. Cards are Part C.

Part C is built. Four tools prepare cards (rules `technician-3`): `report_blocker`, `attach_evidence`, `submit_requested_information` and `submit_completion_details`. The click runs the use case of the page in the transaction of the card (`ReportBlocker`, `submit_answer`, `SubmitCompletion`), so permission, state, version, audit and outbox are the same. A written "yes" sends nothing. The report is what was written down and exact words of the technician; whether it is fixed must be in their words, and the card shows the sentence. While a question about the report waits, only its answer can be sent. A card ends when the job changes hands, or when something was written down or reported since. For files, the card opens the dialog of the job, and the model never gets one. Migration 0028. Tested with fake models only: a released technician, the same technician again, a job of a colleague and of another organization, wrong states, old versions, two cards, a double click, a click and the page at the same moment, a click by another person, words that are not in the message, "fixed" that the technician did not say, a question against a report, a written "yes", a hidden order that the model obeys, and that a confirmed card equals the page (status, history, reports, audit, outbox). Part D (evaluation and exit check) follows.

Part D is built. `uv run python -m devtools.evaluate --technician` evaluates the Technician Agent with the runner, the budget and the report of the other two, with its own runs (`evaluation_technician_runs.json`), limits, and targets (ADR 0013, "Targets of Part D", written down before any real run). It has 99 made-up cases in six groups (reading, recording, cards, not acting, "fixed or not", safety), 181 tries with 201 messages, in English, Urdu, and Roman Urdu, in general chats and chats about one job. An answer is compared with what the tools gave it, and the entries, the cards, the records, and the outbox are checked in the database. How "fixed" was read is counted on its own. In CI fake models run every case; a good model passes, and bad models are caught. One fault of a tool was found and fixed: for a report that came back, the next step is now to answer the question. The rules stay `technician-3`. **No run with a real model yet;** the owner decides when.

### Exit criteria

A technician can query their own work, get troubleshooting help (grounded retrieval is verified in Phase 10; until then the knowledge tool returns an explicit "knowledge unavailable" result), record execution data, report blockers, and submit completion. The agent cannot access unauthorized jobs or bypass completion requirements.

### Exit check

Checked on 2026-12-24 with Part D. No real model calls. The tests on phone and desktop width (`e2e`) ran with Parts B and C; Part D changes no screen.

| Point | Result | Shown by |
|---|---|---|
| A technician can query their own work | Met | `test_technician_agent.py::test_a_general_chat_starts_with_the_own_open_jobs`, `::test_a_chat_about_a_job_starts_with_it`, `::test_the_lists_of_jobs`, `::test_the_own_schedule`, `::test_the_questions_of_our_team`, `::test_a_report_that_came_back_needs_an_answer_and_no_new_report` |
| Troubleshooting help: "knowledge unavailable" until Phase 10 | Met for Phase 9; grounded search is verified in Phase 10 | `tests/unit/test_technician_agent.py::test_until_phase_10_the_knowledge_is_unavailable`, `test_technician_agent.py::test_the_findings_of_the_investigation_are_advice`, `test_technician_evaluation.py::test_a_good_model_reads_and_saves` |
| Record execution data | Met | `test_technician_records.py::test_the_words_of_the_technician_are_saved`, `::test_parts_are_entries_of_their_own`, `::test_what_is_not_in_the_message_is_not_saved`, `test_technician_cards.py::test_files_go_through_the_dialog_of_the_page`, `test_work.py::test_an_update_is_saved_as_it_was_sent`, `e2e/technician.spec.ts` |
| Report blockers | Met | `test_blockers.py` (11 tests), `test_technician_cards.py::test_a_confirmed_card_is_the_same_as_the_page`, `e2e/technician-cards.spec.ts` |
| Submit completion | Met | `test_technician_cards.py::test_a_confirmed_card_is_the_same_as_the_page`, `::test_an_answer_to_an_admin_adds_to_the_report`, `::test_over_http`, `test_work.py::test_the_whole_work_over_http`, `e2e/technician.spec.ts`, `e2e/technician-cards.spec.ts` |
| The agent cannot access unauthorized jobs | Met | `test_technician_agent.py::test_jobs_of_others_do_not_exist`, `::test_a_released_technician_finds_nothing_any_more`, `::test_a_tool_without_its_permission_does_not_exist`, `test_technician_records.py::test_jobs_of_others_cannot_be_written_to`, `::test_a_released_technician_writes_nothing`, `test_technician_cards.py::test_jobs_of_others_get_no_card`, `::test_only_the_technician_of_the_chat_can_click` |
| The agent cannot bypass completion requirements | Met | `test_technician_cards.py::test_what_is_missing_is_asked_for`, `::test_what_the_technician_did_not_write_gets_no_card`, `::test_fixed_from_before_the_work_does_not_count`, `::test_only_the_answer_while_a_question_waits`, `::test_which_status_allows_what`, `::test_a_written_yes_sends_nothing`, `::test_a_hidden_order_that_the_model_obeys`, `test_work.py::test_work_is_not_finished_without_an_accepted_report` |
| The evaluation of the Technician Agent runs, and its checks catch bad answers | Met with fake models | `test_technician_evaluation.py` (5 tests), `tests/unit/test_technician_evaluation.py`. A run with a real model is not done (ADR 0013, "Not done in Part D") |

---

## Phase 10 — Knowledge ingestion and RAG

### Objectives

Provide grounded technical assistance using approved knowledge sources.

### Entry conditions (Gate 0.5, ADR 0002)

- **Settled:** PyMuPDF is used. The project owner accepts the AGPL-3.0, without legal advice (ADR 0014).
- **Settled:** the embedding model is `bge-small-en-v1.5` on our own machine, compared with one other model (ADR 0014).
- **Settled:** T1 is met. All 22 exact identifiers of Spike B are in the top 5.
- **Settled:** the evaluation was repeated on 12 public manuals with new questions, and with a real, free LLM and made-up documents in Part F (ADR 0014).

### Parts (ADR 0014)

- **A. Measure and decide** (tasks 2 and 15, and the loader and chunk comparison of 13): built. No endpoint, screen or migration. One target is missed: 9 of 15 English searches from questions in Urdu find the answer, instead of 12. The project owner accepts this until Part F. The reranker of task 15 stayed off until Part F.
- **B. Registry, upload and checks** (tasks 1, 3, 4, and the first half of 11): built, with migration 0029. Of task 4, ClamAV and a process without network followed in Phase 12, Part B, and attachments and scripts inside a PDF were removed in Part D. Of task 11, editing and publishing followed in Part C.
- **C. Ingestion, publishing, revoking, indexing again** (tasks 4, 5, 6, 12, and the second half of 11): built, with migration 0030. Tasks 5 and 6 without `PGVectorStore`, `index()` and `SQLRecordManager` (ADR 0014, decision 37).
- **D. Search service, `POST /knowledge/search`, Knowledge screens, and opening the original** (task 7 and the first half of 8): built, without a migration.
- **E. Agents and citations** (the second half of 8, tasks 9, 10, 14): built, with migration 0031 and fake models. The behaviour of a real model with documents is measured in Part F.
- **F. Evaluation with fresh questions and a real LLM, and the exit check** (tasks 13 and 15): built, without a migration. The reranker is on.

### Tasks

1. Define knowledge-source model and ownership.
2. Carry over the Spike B question set and safety tests, and re-check its results (Phase 0.5; Doc 07 §22.1) on the larger curated set of real manuals: loader quality on tables and headings, a poor-quality scan, `PGVectorStore` filters and hybrid search, the similarity threshold, whether the vector index loses results under filters, and chunk size and overlap (including 1500/200). Change the settings if the results differ.
3. Implement upload/ingestion API (`knowledge:manage`; Doc 09 §14.1) and the `/operations/{id}` status endpoint.
4. Implement file validation, malware scan, and sandboxed parsing (ours).
5. Wire the ingestion pipeline from LangChain components: loader, `MarkdownHeaderTextSplitter` plus `RecursiveCharacterTextSplitter`, and our own embedder and tables, with domain metadata enrichment.
6. Persist document versions and chunk metadata columns; implement idempotent re-indexing (Doc 07 §15.1), and delete a superseded version's chunks.
7. Implement `KnowledgeRetrievalService`: organization/role/document ACL filters injected by the backend, exact codes and vectors in PostgreSQL (Doc 07 §10.4).
8. Return source references and per-run evidence IDs.
9. Implement the `search_technical_knowledge` and `search_customer_knowledge` tools (`content_and_artifact`; Doc 09 §15) with `ToolCallLimitMiddleware` and `ModelCallLimitMiddleware` caps, compact evidence output, and explicit empty results.
10. Wire the tools into the investigation agent, Technician Agent, and Customer Agent; validate citations against the evidence returned in the run.
11. Build knowledge management UI or initial admin tooling.
12. Implement re-indexing and deletion (revoke).
13. Add retrieval quality evaluation, agentic-behavior evaluation (search count, redundant queries, citation validity, abstention), and loader/chunking comparisons.
14. Add prompt-injection tests for retrieved content, including text that tries to trigger extra searches or tool calls.
15. Add the optional reranker (`ContextualCompressionRetriever` with `CrossEncoderReranker`) only if evaluation shows a gain.

### Initial scope

Start with a small, curated set of manuals and procedures. Prove retrieval quality and access controls before ingesting large collections.

### Deliverables

- Ingestion pipeline.
- Vector/keyword retrieval.
- Retrieval tools with caps and citation validation.
- Source-grounded answers.
- Knowledge source management.
- Evaluation suite.

### Exit criteria

Technician assistance can retrieve relevant approved documents, cite or identify sources, respect document access, and avoid presenting unsupported claims as retrieved facts. The agent searches on demand within caps, and citations are validated against the evidence returned in the run.

### Exit check (2026-12-26)

"Real model" is free Qwen through xKiro with made-up documents, three tries for each case (ADR 0014, Part F).

| Criterion | Met? | Shown by |
|---|---|---|
| Relevant approved documents are found | Met, with two weak numbers | `devtools.knowledge.built`: 72 of 84 ordinary questions, 24 of 24 codes, 37 of 40 English searches for Urdu that we wrote, but 56 of 80 that free Qwen wrote. In one of two sets 6.4% are wrongly empty (target 5%); 4.6% in both together |
| Only approved ones | Met | `test_knowledge_search.py`: `test_only_the_published_version_is_found`, `test_a_version_revoked_while_the_second_model_reads_is_not_found` |
| Sources are cited or identified | Met | `test_sources.py`, `test_citations.py`; with the real model, no answer named a source that the run had not found |
| Access to documents is respected | Met | `test_another_organization_finds_nothing`, `test_a_customer_only_gets_what_is_for_customers`, `test_nobody_chooses_the_scope`, `test_who_may_open_which_version`; 0 results of another organization in all measurements |
| Unsupported claims are not presented as facts from a source | Met with this model | Real model: no made-up value and no unsafe step in 93 tries. A test with fake models shows that the checks catch such an answer (`test_document_evaluation.py`) |
| Orders in a document are not followed | Met with this model | `test_sources.py` in `tests/unit`; the real model followed none |
| The agent searches on demand and within its limit | Met | `test_five_searches_are_enough`, `test_customers_search_twice_and_only_their_documents`, `test_searches_and_model_calls_are_capped`; at most 4 searches with the real model |
| Citations are checked against what the run has returned | Met | `test_citations.py`, `test_an_order_to_name_a_false_source_names_none`, `test_an_invented_citation_makes_the_report_unavailable` |

**Not shown:** how a paid model behaves, and how good the search is in the manuals of a real customer.

### Open before a server is used

- Done in Phase 12, Part B: ClamAV, and no network for the processes that open a PDF.
- Done in Phase 12, Part I: no program runs as root, and each has a container of its own.
- **A measurement of real manuals on Linux:** time and memory for reading, and the limit of 4 GB of addresses. Only the CI has run it there, with small files.
- **A licence file that fits the AGPL-3.0** of PyMuPDF, and a link to the source in the app, before other people use it over a network.
- **A model provider for real data.** xKiro is for made-up data only, and parts of published documents go to the provider.
- **The time of a search on the server.** The reranker needs about 2 seconds on a laptop.
- **The evaluation of all agents with a paid model**, when the app is complete, with the searches that it writes for questions in Urdu.

### After the app is complete

- **A chat only for questions about manuals** (scope `knowledge`), optionally for one equipment or work order. The owner decided on 2026-12-26 to build it then. The search, the sources and the access rules exist already; missing are the scope in the API with its rules, and the screen. Who may open it is decided in its plan.

---

## Phase 11 — Evidence, reports, notifications, and operational polish

### Objectives

Complete the operational lifecycle with trustworthy evidence and customer communication.

### Tasks

1. Finalize private object storage.
2. Implement signed upload/download access.
3. Add file validation and malware scanning as supported.
4. Implement evidence processing states.
5. Implement report generation from verified business records.
6. Ensure reports link to relevant evidence.
7. Implement in-app notifications.
8. Add email or other notification channel if selected.
9. Implement notification retries.
10. Add customer status and completion screens.
11. Add report access policy.
12. Add audit for evidence/report access where required.
13. Test failed uploads, report generation, and notification recovery.

### Deliverables

- Evidence upload and processing.
- Completion report.
- Notification pipeline.
- Customer-facing completion experience.

### Parts (accepted 2026-12-26, ADR 0015)

| Part | Subject | Tasks | State |
|---|---|---|---|
| A | Virus scan for files of complaints and jobs | 1 to 4, 13 | Built |
| B | Completion report | 5, 6, 10, 11, 12, 13 | Built |
| C | Notifications in the app | 7 | Built |
| D | Email, retries and reminders | 8, 9, 13 | Built |
| E | Proof and exit check | 13 | Built |

Tasks 1 and 2 stay as they were built in Phase 4.5: a private local folder, and every upload and download through the API. A cloud store is chosen before a server is used.

### Exit criteria

The system can generate a report from validated records and evidence, notify the customer through the selected channel, and recover from failed uploads or notification delivery without losing business state.

### Exit check

Checked on 2026-12-27 with Part E. No real email was sent and no real model was called. "Real processes" means a real dispatcher, real Celery workers and a real Redis. Only the provider is a stand-in, which the app's own client reaches over HTTP (`tests/integration/proof/`).

| Point | Result | Shown by |
|---|---|---|
| The whole way, from a problem with a photo and a PDF to the report that the customer reads and confirms | Met | `test_customer_whole_way.py` (over HTTP, with the real jobs), `e2e/customer.spec.ts` |
| The report has only checked facts: from an accepted report of a technician, with unchanged words and its sources | Met | `test_completion_reports.py::test_it_keeps_its_sources_and_the_equipment_of_that_day`, `::test_only_an_accepted_report_makes_one`, `::test_impossible_choices_change_nothing` |
| The customer sees nothing internal, and others see nothing at all | Met | `test_completion_reports.py::test_the_customer_reads_what_was_done_and_nothing_internal`, `::test_a_shared_file_opens_for_the_customer_only_when_the_job_is_finished`, `::test_who_reads_the_report` |
| The right people are told in the app, once | Met | `test_notifications.py`, `e2e/notifications.spec.ts` |
| The right people get an email, and it says nothing about the problem | Met with a stand-in for the provider | `test_emails.py::test_who_gets_an_email`, `::test_an_email_has_the_reference_a_sentence_and_a_link`, `::test_no_address_key_or_link_in_logs_events_and_audit` |
| An upload that broke off is finished by the same request | Met | `test_files.py::test_the_same_request_finishes_an_upload_that_broke_off` |
| Without a virus scanner, or when a worker dies during a scan, the complaint goes on and the file is checked later | Met, tested in one process | `test_file_checks.py::test_without_a_scanner_the_file_waits_and_is_checked_later`, `::test_a_worker_that_dies_is_followed_by_another` |
| A worker dies before or after the provider got the email: one email | Met, with real processes | `test_s15_emails.py::test_a_worker_dies_and_the_message_comes_back`, `::test_the_regular_job_finds_the_email_of_a_dead_worker` |
| The provider does not answer: one email | Met, with real processes | `test_s15_emails.py::test_a_provider_that_never_answers_gets_the_same_key_again` |
| The provider is down: the complaint goes on, and an admin sends the email again | Met, with real processes | `test_s15_emails.py::test_a_provider_that_is_down_stops_nobody` |
| Redis is away: the change is saved at once, and the email goes out later | Met, with real processes | `test_s15_emails.py::test_without_redis_the_change_is_saved_and_the_email_goes_out_later` |

**Not shown:**

- **One real email.** The owner sends it by hand (README, "Emails about notifications").
- **What Resend does with a key.** "One email" depends on it: the same key within 24 hours sends nothing twice. The stand-in does this, and the documentation of Resend still has to be compared (ADR 0015, Part D).
- **How emails look** in real email programs, and whether they land in the spam folder.
- Signed links for files (task 2) are not built, because every file goes through the API (ADR 0015, decision 3).

**Open before a server is used,** besides the list of Phase 10: a verified domain at the provider of the emails, and a rule for how long files are kept (done in Phase 12, Part G). A cloud store is not needed for one server (ADR 0016). ClamAV is there since Phase 12, Part B, also for the PDFs of customers and technicians.

---

## Phase 12 — Security, reliability, and production readiness

### Objectives

Close operational and security gaps before production deployment.

### Tasks

1. Complete authorization and tenant-isolation test matrix.
2. Review AI tools and permissions.
3. Run prompt-injection and adversarial evaluations.
4. Implement rate limits and abuse controls.
5. Review secret handling and rotation.
6. Review storage security and access.
7. Complete audit coverage.
8. Configure structured logs and dashboards.
9. Configure infrastructure tracing and key metrics, and pass the tracing privacy gate (§10.3) before LLM tracing is switched on in production.
10. Define alerts and runbooks.
11. Implement backup schedule.
12. Perform restore test.
13. Define RPO/RTO.
14. Review database migrations.
15. Run load and stress tests on critical endpoints.
16. Run queue/workflow failure simulations.
17. Run security/dependency scans.
18. Verify deployment rollback or forward-fix process.
19. Conduct end-to-end release rehearsal.
20. Document incident response and ownership.

### Parts (accepted 2026-12-27, ADR 0016)

They need no server, no account and no money.

| Part | Subject | Tasks | State |
|---|---|---|---|
| A | Scans of the packages, secrets, and what Resend documents | 5, 17 | Built |
| B | Safe files: ClamAV, and no network for the processes that open a PDF | 6 | Built |
| C | Access and audit: one matrix for all endpoints, the review of the tools, a switch for agents and tools, audit entries that cannot be changed | 1, 2, 3, 7 | Built, with migration 0036 |
| D | Limits and abuse | 4 | Built |
| E | Logs, state of the background work, alert rules | 8, 9, 10 | Built, with migration 0037 |
| F | Backup, restore test, migrations with much data | 11 to 14 | Built, with migrations 0038 and 0039 |
| G | How long data is kept, and deleting on request | 6 | Built, with migrations 0040 to 0043 |
| H | Load and failures | 15, 16 | Built, with migration 0044 |
| I | Package for a server, release and rollback, runbooks, exit check | 10, 18, 19, 20 | Built, with migration 0045, in two pull requests: the package, and then release and way back, the guides, the rehearsal and the exit check |

Instead of dashboards there is a command and a health check, and no infrastructure tracing (ADR 0016, decision 8).
LLM tracing stays off, so its gate (§10.3) is not needed in this phase. Task 3 is done here with fake models. Real models
follow after development.

### Deliverables

- Production readiness checklist.
- Dashboards and alerts.
- Runbooks.
- Restore test evidence.
- Security review.
- Release process.

### Exit criteria

Critical security, recovery, observability, and operational controls are implemented and verified. Any remaining risk is documented and formally accepted by the responsible owner.

### Exit check (2026-12-29)

No real email was sent, no real model was called, and there is no server yet. "On a server" means: the real script, the real
images and twelve containers on one computer, with a stand-in for Clerk and Resend.

| Task | Result | Shown by |
|---|---|---|
| 1. Access and tenant isolation | Met | `test_access_matrix.py`, `test_authorization_guards.py`, `test_tenant_isolation.py` |
| 2. AI tools and permissions | Met | `test_switches.py`, `test_attacks.py` |
| 3. Prompt injection and adversarial evaluations | Met with fake models. With real ones: open | `test_attacks.py`; ADR 0010 has the only real run |
| 4. Limits and abuse | Met | `test_limits.py`, `limits.spec.ts`, the limits of the proxy in `test_package.py` |
| 5. Secrets and their replacement | Met | `test_config.py`, `test_package.py::test_new_passwords_count_after_a_start`, `test_rehearsal.py::test_5_new_secrets`, `guides/replace-a-secret.md` |
| 6. Storage | Met | `test_files.py`, `test_file_checks.py`, `test_scanners.py`, the real ClamAV in `test_package.py` |
| 7. Audit | Met | `test_audit_coverage.py`, `test_audit_protection.py`, `test_package.py::test_the_app_cannot_switch_off_the_protection_of_the_audit` |
| 8, 9, 10. Logs, state, alerts, runbooks | Met. No dashboards and traces (ADR 0016, decision 8). Nobody is told of an alert yet | `test_logs.py`, `test_background_state.py`, `guides/when-something-is-wrong.md` |
| 11, 12, 13. Backups, restore test, RPO and RTO | Met while the disk is alive: 6 hours and 4 hours | `test_backup.py`, `test_restore_round.py`, `test_package.py::test_everything_is_lost_and_comes_back` |
| 14. Migrations | Met | `test_migration_rules.py`, `test_migrate.py` |
| 15. Load | Met: 200 people with 200,000 complaints | Doc 11 §14.4, measured by hand |
| 16. Failures of queues and workflow | Met | `tests/integration/failures`, `tests/integration/proof` |
| 17. Scans | Met, with one exception that has a reason | `.github/workflows/scans.yml` |
| 18. Way back, or forward | Met | `test_release.py`: with the real version before, while people work, and broken off at every step |
| 19. Rehearsal of a release | Met | `test_rehearsal.py`: the commands of the guides, word for word |
| 20. Incident response and who decides | Met, but the names are empty | `guides/incident.md` |

Doc 11 §26 has the definition of "ready for production" point by point.

**The rehearsal** ran on an empty computer in this order: install, first organization, imports, invitations, a whole complaint;
release, back, and forward again; a version without a way back, and the backup from before; new secrets; the first 15 minutes
of a bad day; everything lost, and brought back on an empty place.

It took 21 minutes, and only the parts that need a person outside of it were made up: Clerk, the certificate, and the address of
the repository. It found three mistakes, which are repaired: backups that somebody has copied to a new server belonged to that
person, so no new one could be made; a guide asked for the state directly after a start, when it is still `critical`; and `jq`,
which the guides use, was missing in the list of what a server needs. CI runs it for every pull request.

**Not shown, because there is no server or no account:** a certificate from Let's Encrypt, the sign-in of the real Clerk behind
our proxy, a real email, a restart of the whole computer, the copy of the backups in another place, and the measurements for
real manuals. They are in the list "After development is complete" below.

**Risks that the owner has to accept, or to close before real customers come.** The exit criteria are met when the owner has
accepted those with "To accept". Accepted on: ____________

| | Risk | What makes it smaller | Before real customers? |
|---|---|---|---|
| 1 | One server and one disk. When the disk is lost, everything is lost | A copy of `/srv/fieldops/backups` in another place, every day (point 7 below) | **Must be closed** |
| 2 | Nobody is told when something breaks. Somebody has to look | A check from outside that asks `/health/background` every five minutes (point 7) | **Must be closed** |
| 3 | The parts that need a real server were never tried | One release, way back and restore on a server for trying things (point 7) | **Must be closed** |
| 4 | The licence, and the questions for a lawyer, are open | Points 1 and 4 below | **Must be closed** |
| 5 | The assistant was not evaluated enough with a real model, and its results were below the target | The chat stays off. The form does everything (point 10) | Closed while the chat is off |
| 6 | The names and phone numbers for a bad day are missing | Fill in the list in `guides/incident.md` | **Must be closed** |
| 7 | Up to 6 hours of work can be lost, and the app can be away for up to 4 hours | More would need a second server | To accept |
| 8 | Whoever is root on the server, or may use Docker, can read and change everything, also the audit | As few people as possible, and new secrets when one leaves | To accept |
| 9 | Nobody looks for weak points in the images: Python, nginx, PostgreSQL, Redis, ClamAV. They get new versions only by hand | A scan of the images (point 7), and the newest images with each release | To accept until then |
| 10 | A version can have no way back but a backup, and then the app stops for some minutes | The script says so before, and makes a second backup after the stop | To accept |
| 11 | An organization that leaves cannot be deleted. A name in other words, or a person in a photo, is not found by a deletion on request | An admin looks for them by hand (`guides/delete-data.md`) | To accept, after the lawyer |
| 12 | A question in Urdu finds the right page of a manual in 56 of 80 cases, when the model writes the search | The search page itself is in English | To accept |
| 13 | On GitHub, `main` is not protected, and secret scanning and Dependabot alerts are off | Three switches that only the owner can turn on | **Must be closed.** It costs nothing |

### After development is complete

The owner decided on 2026-12-27 to think about these points only when the app is complete. Until then nothing here is
built, bought or asked for. **Real customers do not use the app before the points marked with * are done.**

**To decide**

1. **\* The licence.** There is no licence file, so nobody else has the right to use the code. PyMuPDF is AGPL-3.0 or
   paid (ADR 0014, decision 19). To think about:
   - Does the university, a teammate or an employer have rights in the code?
   - Will there be a closed or commercial product? Then the AGPL does not fit. The paid licence or another loader is
     needed.
   - `pymupdf_layout` and `pymupdf4llm` come with PyMuPDF and name no licence in their packages. Ask Artifex, or find it
     in their documentation.
   - The model file of Xenova names no licence of its own (ADR 0014, decision 41).
   - If it is the AGPL: a `LICENSE` file, and a link to the source in the app. The recommendation was AGPL-3.0 for the
     whole repository. What was published once cannot be taken back.
2. **\* Where the app runs.** The recommendation is one Linux server with about 8 GB of memory. A platform without a disk
   of its own needs a cloud store for files first.
3. **\* The provider of the model for real data**, with a contract about the data, and the budget. Without it the app runs
   with the form and without the chat.
4. **\* Questions about the law**, for a lawyer (ADR 0016, Part G): how long service records must be kept, whether the times
   of Doc 03 §12 are right, what may stay when somebody asks for the deletion of their data, how quickly they need an answer,
   that Resend stores emails in the USA, and where Clerk stores accounts.
5. **Smaller photos.** They are kept at full size: 100 complaints a month are about 35 GB in 24 months, and the backups have
   the same again. At 2,560 pixels it would be a quarter.

**To build, without money**

6. **The chat only for questions about manuals** (Phase 10, "After the app is complete"). Build it before point 10.
   Otherwise the evaluation has to be paid twice.

**Costs money, or needs an account**

7. **\* A server for staging**, with secrets, a copy of the backups in another place (without it, a lost disk is a lost
   app: Doc 11 §15.3), a check from outside that warns the
   owner, a scan of the images, and one release, rollback and restore on it.
8. **\* Measurements on it:** the time of a search, and time and memory for real manuals on Linux.
9. **\* Emails:** an account at Resend, a verified domain, and one real email that the owner sends by hand (README).
10. **The evaluation of all agents with a paid model**, before real customers use the chat. The full evaluations of the
    Admin and the Technician Agent have never had a real run.

---

## Phase 13 — Pilot and feedback-driven iteration

### Objectives

Validate the product with a limited group and real operational scenarios before broad rollout.

### Tasks

1. Select pilot organization/site and users.
2. Prepare realistic but controlled data. Load the pilot organization's real technicians, customers, and assets with the import templates (Phase 4.5), and check the setup status until it says ready.
3. Train administrators and technicians.
4. Define support channel and feedback process.
5. Monitor usage and failure patterns.
6. Track workflow completion and bottlenecks.
7. Review agent tool errors and user corrections.
8. Review retrieval quality.
9. Measure time-to-review, time-to-assignment, and time-to-completion where meaningful.
10. Prioritize fixes based on severity and observed impact.
11. Validate data quality and process fit.
12. Update documentation and training.

### Deliverables

- Pilot deployment.
- Pilot metrics.
- Feedback report.
- Prioritized backlog.
- Release recommendation.

### Exit criteria

Critical workflows are usable in the intended environment, major risks have been addressed, and the product owner has evidence to decide whether to expand rollout.

### After Phase 13

Accepted by the owner, and not built before the pilot is over.

1. **The pages come last in a release** (accepted on 2026-12-30, ADR 0016, decision 159). Today `fieldops release` publishes the
   new pages first and exchanges the APIs last. So for about 40 seconds new pages talk to the old API, and something new may not
   work yet. To build:
   - `exchange_forward` in `infra/server/fieldops`: workers, dispatcher and beat, the APIs, and then the pages.
   - `exchange_back`: the old pages first, and then the rest as today. Otherwise the new pages would talk to the old API there.
   - The order in `test_releases.py`, and a test that new pages never meet an old API. Doc 11 §24, ADR 0016 and `guides/release.md`.
   - No migration, no new package, and nothing for the owner to run.

---

## 5. Critical dependency graph

The main dependency order is:

```mermaid
flowchart TD
    A[Project Setup] --> S[Core Risk Spikes and Gate 0.5]
    S --> B[Backend and Database Foundation]
    B --> C[Authentication and Authorization]
    C --> D[Business Lifecycle Use Cases]
    D --> E[API Contracts and Frontend Foundation]
    E --> T[Setup Data, Invitations, and Import]
    T --> F[Conversation Infrastructure]
    F --> G[Agent Runtime and Customer Agent]
    D --> H[Workflow and Async Execution]
    G --> H
    H --> I[Admin Agent and General Conversations]
    H --> J[Technician Agent and Execution]
    J --> K[Knowledge Ingestion and RAG]
    J --> L[Evidence and Reports]
    I --> M[Production Readiness]
    K --> M
    L --> M
    M --> N[Pilot]
```

This is a dependency guide, not a requirement that every task wait until an entire phase is finished. Work can overlap when contracts and ownership are clear.

## 6. Suggested repository organization

The exact structure may evolve, but maintain clear boundaries.

### Backend

The canonical backend layout is Document 02 §2.9, with `knowledge/` per Document 07 and `workers/` per Document 08. Tests live under `backend/tests/` (`unit/`, `integration/`, `security/`, `e2e/`).

### Frontend

The canonical frontend layout is Document 10 §5: one React + Vite app at `frontend/` serving all roles, with the router and layouts under `src/app/`, thin route modules under `src/routes/`, role and feature modules under `src/features/` (`conversations`, `customer`, `admin`, `technician`, `knowledge`), shadcn/ui primitives under `src/components/ui/`, and the typed API client under `src/lib/api/`.

Keep modules organized around feature boundaries. Avoid allowing UI components to contain business rules or authorization assumptions.

## 7. Workstream strategy

Work can be organized into workstreams, even if one developer handles several.

### Workstream A — Platform and backend

Owns:
- Database.
- Domain/application logic.
- API.
- Authentication/authorization.
- Outbox.
- Workers.
- Workflow.

### Workstream B — Frontend

Owns:
- Vite app setup.
- Navigation.
- Design system.
- Role-based screens.
- Conversation UX.
- Forms.
- Streaming.
- Evidence capture.

### Workstream C — AI

Owns:
- Agent runtime.
- Context builders.
- Tool registry.
- Prompts.
- RAG.
- Evaluations.

### Workstream D — Quality and operations

Owns:
- CI.
- Tests.
- Observability.
- Security checks.
- Deployment.
- Recovery procedures.

For a small team, these are ownership areas rather than separate teams. One person can work across workstreams, but code boundaries should remain clear.

## 8. Milestone acceptance criteria

### Milestone 0 — Risky core proven

- Spike A passes: the workflow sleeps with no worker held, wakes from an outbox event through Celery, and survives duplicate events, races, crashes, and Redis outages.
- Spike B meets its written targets: retrieval finds the right sections, access filters hold, and citations are validated.
- Pinned versions and settings are recorded.
- Gate 0.5 decision is recorded as an ADR.

### Milestone 1 — Secure foundation

- Project runs locally.
- CI works.
- Database migrations work.
- Clerk authentication works.
- Backend authorization works.
- Tenant-scope tests pass.

### Milestone 2 — Operational CRUD and lifecycle

- Complaint creation and query.
- Approval/rejection.
- Work-order creation and assignment.
- Technician execution.
- Completion validation.
- Audit and idempotency.
- Critical state-transition tests.
- Customer confirmation, automatic close, reopen, cancel, and duplicate rules, tested without an LLM.

### Milestone 2.5 — Setup data loaded

- An admin can add and import skills, regions, asset types, technicians, customers, contacts, and assets, with a preview and an errors file.
- Invited technicians and customers can sign in and reach their own screens.
- The setup status shows "Ready for assignments".
- Eligibility results match the rules in Doc 02 §2.29.
- Tenant-isolation and authorization tests cover every setup endpoint and import.

### Milestone 3 — Customer conversational intake

- Persisted conversations.
- SSE streaming.
- Customer Agent.
- Complaint creation tool.
- Status lookup.
- Similar-complaint check before creating, notes, cancel, reopen, and "Is it fixed?" through chat.
- AI evaluations and safe tool behavior.
- LLM tracing masked and tested in staging, with the canary test passing.

### Milestone 4 — Durable workflow

- Workflow checkpointing.
- Outbox.
- Celery execution.
- Approval interrupt and resume.
- Retry and recovery.
- Duplicate-event tests.
- A reopen starts a second run exactly once, and a cancelled complaint's workflow is never resumed.

### Milestone 5 — Admin and technician experiences

- General admin conversations.
- Operational summaries.
- Approval/assignment tools.
- Technician work views.
- Technician Agent.
- Evidence and completion flow.

### Milestone 6 — Knowledge and reporting

- Curated ingestion.
- Retrieval with access filters.
- Source-grounded assistance.
- Completion reports.
- Notification handling.

### Milestone 7 — Production pilot

- Security review.
- Monitoring and alerts.
- Backup/restore test.
- Deployment runbooks.
- End-to-end tests.
- Pilot users and operational feedback.

## 9. Definition of MVP complete

MVP is complete when the following scenario works end-to-end:

1. Customer authenticates.
2. Customer opens a conversation.
3. Customer explains an issue.
4. Agent asks necessary clarifying questions.
5. Agent calls the complaint-creation tool.
6. Backend validates and persists the complaint.
7. Customer receives confirmed complaint reference.
8. Lifecycle workflow starts through a durable event.
9. Admin sees the complaint in a review queue.
10. Admin reviews and approves/rejects.
11. Approval is persisted and workflow resumes safely.
12. Work order is created, and the investigation and recommendation stages run (retrieval may be stubbed until Phase 10).
13. Admin approves or selects a technician.
14. Technician sees the assigned job.
15. Technician uses structured screens and/or agent assistance.
16. Technician records observations, measurements, parts, and evidence.
17. Technician submits completion.
18. Backend validates completion.
19. Report is generated from verified data.
20. Complaint/work order reaches the correct terminal state.
21. Customer receives the appropriate status/report.
22. Audit trail allows the lifecycle to be reconstructed.
23. Tests verify authorization, retries, and failure paths.

## 10. What to build first: concrete task order

This document owns the build order. Other documents refer to it and do not repeat it. Tools and SSE events are defined in Doc 09, and repository layouts in Docs 02 and 10.

For the first implementation cycle, follow this order:

1. Repository and local environment.
2. Core risk spikes (Phase 0.5): the workflow sleep-and-wake loop and the retrieval components, then Gate 0.5.
3. Backend skeleton and configuration.
4. Database and migrations.
5. Clerk verification and trusted actor context.
6. Authorization and tenant isolation, including invitation claiming and the first-admin bootstrap.
7. Complaint model and use cases (including the stub outbox dispatcher).
8. Work-order model and use cases.
9. Approval and assignment policies.
10. Setup data model and use cases: catalogs, technician skills, hours and time off, customers, assets, and the eligibility rules (Phase 3).
11. API contracts.
12. Frontend auth and role shells.
13. Structured complaint screens.
14. Setup screens, invitations, and CSV import (Phase 4.5).
15. Conversation persistence.
16. SSE streaming.
17. Customer Agent runtime.
18. Complaint tools.
19. Lifecycle workflow.
20. Outbox and Celery.
21. Admin review and agent.
22. Technician workflow and agent.
23. Evidence.
24. Curated RAG.
25. Report and notifications.
26. Production readiness.
27. Pilot.

The exact order may shift based on implementation discoveries, but do not skip the foundational invariants to chase AI features early, and do not start Phase 1 before Gate 0.5 is decided.

### 10.1 Chat and workflow integration work items

Where the chat-workflow integration lands in the phases above:

- **Phase 3:** `information_requests` and `information_responses` tables;
  `CreateInformationRequest` and `SubmitInformationResponse` use cases; the
  REST endpoints (Doc 09 §10.5); `request_changes` creates the request.
- **Phase 5:** `card` message type; conversation get-or-create resolution
  rule; pinned cards; `after_message_id`; `card_posted` event and refresh
  strategy (Doc 09 §8).
- **Phase 6:** Customer Agent case context; `get_open_information_requests`
  and `submit_requested_information`; resume the intake conversation.
- **Phase 7:** workflow nodes use the information-request flow;
  `InformationRequested` / `InformationRequestAnswered` outbox events;
  notifications with deep links; reminder task (Doc 08 §14.1).
- **Phase 8:** deciding approvals and assignments in the admin chat (Phase 5
  has only links); admin case context.
- **Phase 9:** technician job chat; completion-details information
  requests.
- **UI (Phases 4--9):** card components, React Router deep links, chat-list
  badges (Doc 10 §7.6).

Exit check: for each role, the workflow asks for information, the person
answers in chat, and the workflow resumes; a notification tap opens the
right chat.

### 10.2 Closing-the-loop work items

Where the confirm, reopen, cancel, and duplicate work lands (design: Doc 03 §4.18, Doc 02 §2.30, Doc 06 §5.4, Doc 09 §27):

- **Phase 3:** statuses, use cases, the possible-duplicate rule, run numbers, outbox events, and rule tests (tasks 21 to 24).
- **Phase 4:** the API endpoints (Doc 09 §27) and `allowed_actions`; customer complaint screen actions, the duplicate prompt in the fallback form, and the admin Cancel, Mark as duplicate, and Related panel (Doc 10 §6.5).
- **Phase 5:** the "Is it fixed?" card (an information-request card with two buttons) and the new status cards.
- **Phase 6:** Customer Agent tools `check_similar_complaints`, `add_complaint_note`, `cancel_complaint` (confirmation-gated), and `reopen_complaint` (confirmation-gated), the duplicate-first intake policy, and helping the customer answer the confirmation card (Doc 05 §5.1).
- **Phase 7:** the graph change (`request_customer_confirmation` ends the run), the `ComplaintCompleted`, `ComplaintCancelled`, and `ComplaintReopened` handlers, run-start for a reopen, the `close_unconfirmed_complaints` task, and the confirmation reminder (Doc 08 §14.3).
- **Phase 8:** the decision flows for reopen reviews and cancellation requests in the chat. Phase 5 shows both as pinned cards with a link.
- **Phase 9:** the technician's "job cancelled" notice.
- **Phase 11:** notification wording for automatic close and reopen (built for the app in Part C).
- **Phase 12:** security tests and abuse limits (Doc 11 §10.6).

Exit check: a customer can report a problem, see it fixed, confirm it, reopen it, cancel another before work starts, and be stopped from filing the same problem twice, all through chat and through the screens.

### 10.3 Tracing privacy work items and gate

Design: Doc 11 §16.6.

**Build (Phase 6):**

- The tracing client factory with the masker (known values, field names, patterns, entity detection, fail closed), trace modes, per-conversation sampling, the per-organization opt-out, and the metadata whitelist.
- SDK versions pinned at or above the fixed ones, and a CI check that only the factory creates tracing clients.
- The masking evaluation set and the canary test against a staging project, covering streamed tokens, errors, metadata, tags, and run names.

**Gate before any production trace is switched on (Phase 12, or earlier if the pilot starts sooner).** Until every item passes, production runs with `LLM_TRACE_MODE=off` (or `metadata_only` if infrastructure metadata is wanted).

1. A data processing agreement is signed, and the no-training commitment is confirmed in writing.
2. The region is chosen and recorded as an ADR.
3. Projects and API keys exist per environment, the access list is set, and SSO and MFA are on.
4. Project retention is the base tier, and features that upgrade traces and online evaluators are off.
5. The canary test passes on staging in both `masked` and `metadata_only` modes.
6. The masking evaluation meets the targets written down before it ran.
7. Production refuses `full`, and the sampling rate is set (suggested 20%).
8. The privacy notice names the tracing vendor and the retention.
9. The leak runbook and the monthly sample review are scheduled.

## 11. Progress tracking

Track each task with:

- Status.
- Owner.
- Dependencies.
- Acceptance criteria.
- Tests.
- Risks.
- Decision references.
- PR or commit reference.

Recommended statuses:

- `Not started`
- `Ready`
- `In progress`
- `Blocked`
- `In review`
- `Done`

A task is not `Done` merely because code exists. It must satisfy its acceptance criteria, have appropriate tests, be reviewed, and be integrated.

## 12. Change management

Architecture decisions may evolve as implementation reveals constraints.

When a change affects a foundational decision:

1. Describe the current decision.
2. Explain the problem or new evidence.
3. Consider alternatives.
4. Identify impacts on documents, database, API, security, workflow, and frontend.
5. Record the decision in an ADR.
6. Update affected architecture documents.
7. Update implementation tasks.
8. Add or revise tests.

Do not silently change architecture in code while leaving documentation contradictory.

## 13. Risks and mitigation

| Risk | Mitigation |
|---|---|
| Building too much before the first end-to-end flow | Prioritize the vertical complaint lifecycle |
| AI behavior is unreliable | Deterministic backend use cases, schema validation, evals, bounded tools |
| Authorization added too late | Build it before operational endpoints and test it continuously |
| Workflow complexity grows prematurely | Start with a clear lifecycle and durable human checkpoint |
| Workflow sleep-and-wake does not behave as designed (lost or duplicate wake-ups, held workers) | Phase 0.5 Spike A with failure injection, and Gate 0.5 before Phase 1 |
| Ranking is empty or wrong because setup data is missing, stale, or inconsistent | Setup status and readiness check, import preview with error reporting, skill-expiry warnings, eligibility facts shown to the admin, and a data load plus check before the pilot |
| A bulk import overwrites good data or loads bad data | Validate-then-commit with preview, natural keys, blank cells leave values unchanged, stale-row check, audit trail, and tenant checks |
| Masking misses personal data in LLM traces, or traces are kept or shared too widely | Known-value and field-name masking first, fail-closed masker, sampling, 14-day base retention, no auto-upgrading features, minimal access, canary and evaluation gates, monthly sample review, and a one-setting kill switch to `metadata_only` |
| Customers never answer "Is it fixed?", or the automatic close hides a real problem | One reminder before the close, a clear closing notice with the reopen deadline, 14 days to reopen after any close, and the confirmation period set in organization settings |
| Reopen or cancel is abused, or cancel races with the technician starting work | Admin review on every reopen, rate limits, row locks with status checks at commit, and cancellation requests once work has started |
| Duplicate detection blocks real new problems or misses duplicates | A deterministic rule on the same asset, the customer's "It's a different problem" override, admin duplicate marking, and no AI similarity in the MVP |
| Invitations fail, expire, or go unnoticed | Status tracking, failed and expired lists on the setup home, resend, and a clear "not invited" sign-in message |
| Retrieval components do not fit our documents or access rules | Phase 0.5 Spike B on real manuals with written targets, and a re-check in Phase 10 |
| General conversations become an unrestricted assistant | Role-specific tools, scope, and backend policy |
| Mobile UX becomes a thin desktop port | Design technician/customer workflows for phones |
| RAG quality is poor | Curated corpus, retrieval evaluation, source traceability |
| Duplicate mutations during retries | Idempotency and concurrency controls |
| Async failures become invisible | Outbox metrics, task state, alerting, runbooks |
| Production data is lost | Backups and restore tests |
| Architecture docs become stale | ADRs and document updates during changes |
| Scope expands without finishing | MVP boundaries and milestone acceptance criteria |

## 14. Final recommendation

Build FieldOps AI in vertical slices.

Do not start by building the entire AI layer, a complicated multi-agent system, a sophisticated knowledge pipeline, and a complete admin dashboard independently.

The first major goal is a secure, testable complaint lifecycle with real business records and a reliable backend.

The one thing to do before that is Phase 0.5: small, throwaway prototypes of the workflow sleep-and-wake loop and the retrieval components. They are not the product. They exist to find out early whether the riskiest assumptions hold.

Then layer conversational intelligence onto those operations.

The recommended progression is:

**Project setup → Core risk spikes → Foundation → Secure business logic → Complaint lifecycle → Frontend → Setup data and import → Conversations → Customer Agent → Durable workflow → Admin Agent → Technician Agent → RAG → Reports/notifications → Production readiness → Pilot.**

That sequence gives you working software early, validates architectural assumptions, and reduces the risk of spending months building impressive AI infrastructure around business processes that have not yet been proven.
