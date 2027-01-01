# 00 --- Changelog

This file is the only place where the revision history lives. Documents 01 to 12 describe the current design and contain no revision notes. The decision register in Doc 01 §1.16 is the canonical summary of cross-document decisions.

## Revision 1.1 -- Consistency update

Resolves the cross-document inconsistencies found in Documents 01--12.

### Decisions applied

1. **Tenancy:** tenant = organization; customer accounts belong to one organization; staff join via `organization_members`; `organization_id` on every operational table; RLS deferred.
2. **Intake:** chat-first, plus a thin `POST /api/v1/complaints` fallback using the same use case.
3. **Frontend:** one Expo (React Native) app for all roles, including admin. No separate web app; Expo Web only if validated.
4. **Async dispatch:** business change + outbox row in one transaction, then dispatcher, Celery, graph resume. Lifecycle graphs run only in Celery workers.
5. **Approvals:** application use cases are the only writers; workflow nodes verify/load (`apply_*` renamed `load_*`).
6. **Statuses:** one lowercase vocabulary (Doc 03 §4.6); no draft state.
7. **Lifecycle:** added `create_work_order`; MVP allows one open work order per complaint; investigation and recommendation included in the Phase 7 workflow (retrieval stubbed until Phase 10).
8. **Gaps filled:** new tables (investigation reports, recommendations, completion submissions, notifications, knowledge versions, ingestion jobs, task failures); new endpoints (`/me`, knowledge management, `/operations`).
9. **Review decisions:** `approve`, `reject` (terminal), `request_changes` (to `awaiting_customer_info`); assignment retry cap then manual assignment.
10. **Conventions:** single complaint graph; conversation `scope` enum; `resource:action` permissions; tool and SSE names owned by Doc 09; repo layout owned by Doc 02; build order owned by Doc 12.

### Assumptions to confirm

- Tenant model and one-open-work-order rule (items 1 and 7) follow the proposed defaults.
- Assignment retry cap default is 3.
- `approved` remains a short-lived complaint status before work-order creation.

### Per-document changes

| Doc | Main changes |
|-----|--------------|
| 01 | Expo app, tenancy goals/invariants, outbox in diagrams, new lifecycle diagram, decision table rows, decision register §1.16 |
| 02 | Canonical statuses, outbox-only dispatch, graphs in workers only, investigation as graph node, canonical module tree, fallback endpoint |
| 03 | §4.0 organizations, §4.6 status vocabulary, approval ownership, work-order rule, §4.12--4.15 new tables, table inventory |
| 04 | Org membership, canonical actor context, new permissions |
| 05 | Actor context, event/tool names defer to 09, diagram and module layout updates |
| 06 | New graph and node table, `load_*` nodes, request-changes, retry cap, PostgreSQL checkpointer |
| 07 | Org scoping, `knowledge:manage`, version table reference |
| 08 | `workers/` layout, `organization_id` in envelope, channels, `task_failures` |
| 09 | `/me`, fallback complaint endpoint, scope enum, event list, decision values, knowledge/operations endpoints, canonical tools |
| 10 | Single Expo app decision, `/me`, scopes, confirmation event, build order defers to 12 |
| 11 | Colon-style permissions, actor context, MVP scope (no departments/sites), fallback form, sequencing |
| 12 | Outbox in Phase 3, workflow stages, conversation screens in Phase 5, tools/events by reference, layouts by reference |

### Second-pass verification fixes

- Removed leftover "React client/app" wording (Docs 01, 04, 09) in favor of the Expo app.
- Aligned channels: WhatsApp and SMS are deferred in Docs 01, 02, and 08.
- Renamed `actor_user_id` to `actor_id` in the Doc 06 decision example.
- Replaced non-canonical tool names in Doc 05 (`approve_complaint`, `assign_technician`, `request_additional_information`) with the Doc 09 §15 names.
- Aligned permission names: Doc 11 now uses `evidence:upload_assigned`; Doc 04 gained `work_order:read_assigned`.
- Clarified in Doc 09 §11.4 that API decision verbs map to stored outcomes (`approved`, `rejected`, `changes_requested`).
- Fixed indentation artifacts in several diagrams and code blocks (Docs 01, 02, 05, 07, 08).
- Verified: all 78 cross-document section references resolve; code fences are balanced in every file.

## Revision 1.2 -- Agentic retrieval (`create_agent` only)

Retrieval is now agentic: agents built with LangChain `create_agent` call retrieval tools on demand, instead of the system retrieving once up front. No deep-agent harness is used; one can replace the agent later behind the same tool.

| Doc | Change |
|-----|--------|
| 07 | New §10.6 (tool contract, backend-injected scope, compact evidence, search caps, grounding, logging); investigation node rewritten as a bounded agent loop; diagrams and principle 11 updated; agentic retrieval evaluation added |
| 05 | All agents use `create_agent`; knowledge tools are agentic-RAG tools; context assembly no longer pre-loads knowledge; decision-table row added |
| 06 | `investigate_complaint` runs a bounded agent loop; reruns from scratch on retry, persists only the validated report |
| 09 | Knowledge tool contracts in §15 (arguments, injected context, result shape, default caps); `/knowledge/search` is for UI only |
| 11 | Retrieval-tool controls in §7.2; agentic evaluation criteria; extra adversarial tests |
| 12 | Phase 7 stubs the retrieval tool; Phase 10 implements tools, caps, citation validation, and agentic evaluation |
| 01 | Decision register row 11 |

Default caps (adjustable): investigation 5 searches per run, technician 5 per turn, customer 2 per turn.

## Revision 1.3 -- LangChain prebuilt RAG components

Based on LangChain's current docs, the generic RAG pipeline now uses prebuilt components. Custom code is limited to what is specific to FieldOps.

| Stage | Use (LangChain) | We still build |
|-------|-----------------|----------------|
| Load/parse | `BaseLoader` implementations: `PyMuPDF4LLMLoader` or `DoclingLoader` (picked by spike), `PyPDFLoader` baseline, `UnstructuredLoader` | Validation, malware scan, sandboxing, quality checks |
| Split | `MarkdownHeaderTextSplitter` then `RecursiveCharacterTextSplitter` | Post-processing only where evaluation shows a need |
| Embed | `Embeddings` integration | Model/version tracking |
| Store/search | `PGVectorStore` (replaces deprecated `PGVector`) with native hybrid search | Table, indexes, org/ACL/status filters |
| Retriever/rerank | `as_retriever`; optional `ContextualCompressionRetriever` + `CrossEncoderReranker` | Thin `KnowledgeRetrievalService` |
| Re-indexing | Indexing API `index()` + `RecordManager` (if spike confirms) | Version lifecycle; fallback deterministic chunk IDs |
| Agent tool/limits | `@tool(response_format="content_and_artifact")`, `ToolCallLimitMiddleware`, `ModelCallLimitMiddleware` | Evidence IDs, citation validation, time/size caps |

| Doc | Change |
|-----|--------|
| 07 | New §3.1 (build vs reuse), §9.2 rewritten for `PGVectorStore`, hybrid search and extraction/chunking now use LangChain, slimmer module layout, new decision rows, §22.1 verification gates |
| 03 | `knowledge_chunks` managed through `PGVectorStore`; optional record-manager table |
| 09 | Tool implementation note (artifact responses, middleware caps) |
| 11 | Parser sandboxing, dependency pinning, embedding-provider data handling |
| 12 | Phase 10 rewritten: component spike first, then wiring |
| 01, 02, 05, 08 | Register row 12 and small alignment notes |

Items to confirm in the Phase 10 spike (Doc 07 §22.1): loader choice on real manuals, `PGVectorStore` with an Alembic-managed table, indexing-API compatibility, and package locations for retriever/reranker helpers.

## Revision 1.4 -- Chat and workflow integration

Seven additions that make the chat the place where people see and act on workflow events.

| # | Addition | Where |
|---|----------|-------|
| 1 | Notification taps open the right chat (deep link with IDs only; app resolves the conversation, access checked server-side) | 08 §14.1, 09 §8.1, 10 §7.6 |
| 2 | Approve/Reject (and other) cards inside the chat; admin items appear as live pinned cards, not copied into every admin chat | 03 §4.4, 09 §8.3, 10 §7.6 |
| 3 | Customer resumes the same intake conversation (get-or-create resolution rule; conversation links to one complaint) | 03 §4.4, 09 §8.1 |
| 4 | Information request records (`information_requests`, `information_responses`) | 03 §4.16 |
| 5 | Tools `get_open_information_requests` and `submit_requested_information`, plus REST fallback | 09 §10.5, §15; 04 permissions |
| 6 | Chat agent told about open requests (case context block rebuilt every turn) | 05 §8.1, §6.5 |
| 7 | Card message type (`approval_request`, `assignment_review`, `information_request`, `status_update`), backend-created only | 03 §4.4, 09 §8.3 |

Related: workflow nodes and sequence diagram (06 §6.4), outbox events and reminders (08 §14.1), use cases (02 §2.28), security controls and tests (11 §6.8, §19), work items by phase (12 §10.1), decision register row 13 (01).

Rule of thumb: the workflow never chats and the chat agent never wakes the workflow. They meet in the database, and the outbox does the waking.

Open policy decisions: reminder escalation, request expiry, and a push channel (WebSocket) for a shared thread (post-MVP).

## Revision 1.5 -- Risk-first build (Phase 0.5 spikes)

Prove the riskiest parts in small throwaway prototypes before building the rest. If they work, the remaining work is mostly ordinary CRUD.

| # | Change | Where |
|---|--------|-------|
| 1 | New Phase 0.5, "Core risk spikes". Spike A: the workflow sleep-and-wake loop (12 scenarios). Spike B: the retrieval components on real manuals. Spike code is throwaway and lives in `spikes/`. | 12 §4 |
| 2 | Gate 0.5 (go, adjust, or stop) decides before Phase 1 starts. The decision is recorded as an ADR. | 12 §4, §8 (Milestone 0), §10 |
| 3 | The component spike moves from Phase 10 to Phase 0.5. Phase 10 now re-checks the results on the larger corpus. | 12 Phase 10, 07 §22.1 |
| 4 | Phase 7 rebuilds the Spike A scenarios as permanent tests and applies the confirmed settings. | 12 Phase 7, 06 §13.1, 08 §20 |
| 5 | New principle 11, new risk rows, dependency graph and progression updated, build order renumbered (now 25 items). | 12 §2, §5, §10, §13, §14 |
| 6 | Decision register row 14. | 01 §1.16 |
| 7 | New §22.1 checks: access filters on both search paths, and the agent retrieval tool (caps, evidence IDs, citation validation, abstention). | 07 §22.1 |

Also in this revision (consistency fixes found while reading):

- Doc 12 Phase 5 SSE list now includes `card_posted`, matching Doc 09 §9.
- Doc 12 §6 frontend layout now matches Doc 10 §5 (`src/features/...`, `src/lib/api/`).

Related: Doc 11 §27 notes that Phase C async cases are first proven in Phase 0.5.

Open items for the spikes: numeric targets for Spike B must be written in the report before it runs; the timebox (suggested one week each) and the real-manuals set need confirming.

Superseded wording: earlier notes in this file and in Docs 07 and 12 that say "Phase 10 spike" mean the retrieval spike, which now runs in Phase 0.5 (Spike B).

## Revision 1.6 -- Setup data (skills, availability, assets, customers)

Technician ranking only works if technicians, skills, availability, assets, and customers are already in the system. Before this revision the tables existed, but nothing wrote to them: no admin screens, no CSV import, no way for people to get logins, and no link from an asset to the skills it needs.

| # | Change | Where |
|---|--------|-------|
| 1 | Setup data model: skill, region, and asset-type catalogs; asset-type-to-skill requirements; technician skills, regions, weekly work hours, and time off (replacing `technician_availability`); extra asset and customer fields; work-order required skills; invitations; import jobs and rows. | 03 §4.17, §14 |
| 2 | Invitation-only sign-up. Admin adds a person, the system emails a Clerk invitation, and the first sign-in links the account on a verified email. First admin created by a bootstrap command. Backend `disabled` status is authoritative on deactivation. New permissions `setup:read`, `setup:manage`, `availability:update_own`. | 04 §5, §6, §7, §9, §12, §16 |
| 3 | Setup use cases (screens and CSV import call the same ones) and the deterministic technician eligibility rules. | 02 §2.29, §2.9 |
| 4 | `recommend_technician` uses the eligibility function. Empty result: reasons, "needs revision" loop, no override in the MVP. | 06 §5.3 |
| 5 | New setup APIs: catalogs, technicians (skills, regions, hours, time off), customers, contacts, assets, invitations, CSV import wizard endpoints, setup status, `GET /me/assets`, work-order required skills. New error codes. | 09 §26, §4.1, §15 |
| 6 | Background work: `validate_import`, `commit_import`, `send_invitation`, `expire_invitations`, `purge_import_data`. No new queue. | 08 §4.5, §4.6, §8, §13.1, §14.2, §15, §22 |
| 7 | Admin setup screens, import wizard, technician "My time off", assignment screen additions. | 10 §6.2, §6.3, §6.4, §22, §23 |
| 8 | Import and invitation controls (formula injection, tenant override, limits, privacy), audit events, retention, and tests. | 11 §9.3, §10.4, §17.2, §18, §19.1, §19.2, §5.3 |
| 9 | New Phase 4.5 (setup screens, invitations, CSV import). Phase 2 adds invitation claiming and the bootstrap command. Phase 3 adds the setup model, eligibility, and a seed script. Phase 7 and Phase 13 updated. Milestone 2.5, principle 12, new risks, graph, and build order (now 27 items). | 12 §2, §3.3, §3.4, §4, §5, §8, §10, §13, §14 |
| 10 | Decision register row 15. | 01 §1.16, §E |

**Resolved by this revision:** Doc 03 open questions 2 (asset at intake is optional) and 7 (availability source and capacity); Doc 04 open questions 6 (first admin), 7 (provisioning policy), and 10 (deactivation).

**Assumptions to confirm** (written into the docs as the current design):

- A technician must hold every `required` skill. `preferred` skills only help ranking.
- Availability is weekly work hours plus time off plus a job cap. No calendar sync. With no time window, a technician must have hours and not be on time off now.
- Technicians can add and cancel their own time off, but not their skills, regions, or hours.
- A region is a named service area, not a map.
- A technician with open assignments cannot be deactivated.
- No override: an ineligible technician is never assigned in the MVP.
- Required skills come from the asset type and can be edited by an admin until the assignment is approved.
- CSV: a blank cell leaves the value unchanged; rows with errors are skipped and valid rows apply; imports never send invitations; time off is not imported.
- Suggested values to confirm: 5,000 rows and 5 MB per file, import files and raw rows deleted 30 days after the job ends, unfinished previews expire after 7 days, invitations expire after 14 days.

**Still open (unchanged):** one open work order per complaint, the assignment rejection cap of 3, reminder escalation, and request expiry.

## Revision 1.7 -- Closing the loop (confirm fixed, reopen, cancel, duplicates)

Before this revision the lifecycle ended when the admin accepted the report. The customer was only told, and could not say "not fixed". There was no customer path to cancel, and only a request sent twice was handled, not the same problem reported twice. Reopen had no path because return visits were out of scope.

| # | Change | Where |
|---|--------|-------|
| 1 | New complaint status `awaiting_customer_confirmation`. After the report is accepted the work order is `completed` and the complaint waits for the customer. Fixed, or no reply for 7 days, completes it. `completed` can be reopened within 14 days. | 03 §4.6, §4.18, 02 §2.5 |
| 2 | New data: complaint closing, cancel, and link fields; `complaint_notes`; workflow run numbers; information request kind `resolution_confirmation` (the only kind that expires); approval kinds `reopen` and `cancellation_request`; settings `confirmation_days`, `confirmation_reminder_days`, `reopen_window_days`. | 03 §4.7, §4.16, §4.18, §8 |
| 3 | Rules: who can cancel or reopen in each status; the cancel and reopen effects; the deterministic possible-duplicate rule; cancel, confirm, and timeout races. | 03 §4.18, §9 |
| 4 | Use cases: `CheckSimilarComplaints`, extended `CreateComplaint`, `AddComplaintNote`, `CancelComplaint` (with cancellation requests), `MarkComplaintDuplicate`, `ConfirmResolution`, `ReopenComplaint`, `CompleteComplaintByTimeout`. | 02 §2.30 |
| 5 | Workflow: the run now ends at `request_customer_confirmation`. Confirm, automatic close, and reopen are use cases. A reopen starts a new run. Cancellation never resumes the graph. | 06 §5.1, §5.2, §5.4, §7, §8, §9, §15 |
| 6 | Background: `ComplaintCompleted`, `ComplaintCancelled`, `ComplaintReopened` handlers; `close_unconfirmed_complaints`; one confirmation reminder. | 08 §4.5, §14.1, §14.3, §15, §22 |
| 7 | APIs: similar complaints, notes, cancel, resolution, reopen, admin cancel and duplicate marking, reopen and cancellation reviews, `allowed_actions`; create complaint gains `confirm_not_duplicate` and `follow_up_of_complaint_id`; error codes `POSSIBLE_DUPLICATE` and `REOPEN_WINDOW_CLOSED`. | 09 §10.2, §10.4, §10.5, §11.1, §15, §16, §27 |
| 8 | Customer Agent: duplicate-first intake and four tools (`check_similar_complaints`, `add_complaint_note`, `cancel_complaint`, `reopen_complaint`); cancel and reopen are confirmation-gated. New permissions `complaint:update_own`, `complaint:cancel_own`, `complaint:resolve_own`, `complaint:cancel`. | 05 §5.1, §6.2, §6.3, 04 §6, §7, §9 |
| 9 | Screens: "Is it fixed?" card, complaint screen actions, duplicate prompt, admin cancel, duplicate, and reopen review, technician cancelled-job notice. | 10 §6.1, §6.5, §7.6 |
| 10 | Security: authorization, races, agent limits, abuse limits, automatic-close fairness, audit events, and tests. | 11 §10.4, §10.5, §18, §19.1, §19.2 |
| 11 | Plan: Phase 3 tasks 21 to 24, §10.2 work items by phase, milestone items, new risks, and updated exit criteria. | 12 §3.3, §3.4, Phase 3, Phase 7, §8, §10.2, §13 |
| 12 | Lifecycle diagram updated and decision register row 16. | 01 §1.16, flow diagram |

**Assumptions to confirm** (written into the docs as the current design):

- A complaint closes automatically 7 days after the customer is asked "Is it fixed?". There is one reminder at day 3. Both are organization settings.
- A customer can reopen within 14 days after any close. After that, the customer starts a new linked complaint. Every reopen goes to an admin review.
- A rejected reopen returns the complaint to `completed`, and the window is not extended.
- Customers cancel directly until the technician starts work. After that they can only ask, and an admin decides. Nobody can cancel once the report is in review or the customer is being asked if it is fixed.
- Any member of the customer account can confirm, reopen, cancel, or add notes.
- Duplicate matching is the same account and the same asset, among open, awaiting-confirmation, and recently completed complaints. With no asset there is no automatic check. No AI similarity in the MVP.
- Admins mark duplicates by cancelling with a link to the original in the same customer account. Admin cancel and duplicate marking are screen actions, with no admin agent tool.
- The graph run ends at the confirmation request instead of waiting for the answer (simpler, no week-long sleeping run).

**Still open (unchanged):** one open work order per complaint, the assignment rejection cap of 3, and escalation of overdue requests other than the confirmation request.

## Revision 1.8 -- Tracing privacy (LLM traces in LangSmith)

Traces from LLM tracing contain prompts, replies, tool arguments, and tool results. In production that is customer data. Before this revision the docs only said "redact LLM traces" and "define retention". This revision decides where traces are stored, what is masked, and how long they live. It was checked against LangSmith's documentation in December 2026.

**Decision (yours):** production traces may include message text, masked (names, phones, emails, addresses). My recommendation was metadata only. The design below makes the masked option as safe as it can reasonably be, and keeps a one-setting switch back to metadata only.

| # | Change | Where |
|---|--------|-------|
| 1 | New LLM trace privacy section: LangSmith cloud in one region chosen once; four trace modes (`off`, `metadata_only`, `masked`, `full`); what a trace may contain; how masking works (known values and field names first, then patterns, then best-effort entity detection, fail closed, one factory, covers streamed tokens); per-conversation sampling; retention and deletion; access; vendor terms; ongoing checks; leak rule. | 11 §16.6 |
| 2 | Supporting edits: new threat asset, infrastructure-vs-LLM trace note, retention and redaction bullets, evaluation dataset rule, leak-and-deletion runbook, environment separation, definition of done, incident category, decisions list (trace retention decided; region and model provider terms still open). | 11 §3.1, §16.4, §17.2, §17.3, §21 to §24, §26, §28 |
| 3 | Tests: masking evaluation with numeric targets set before the run; canary test on a staging project covering inputs, outputs, streamed tokens, errors, metadata, tags, and run names; fail-closed, production-refuses-`full`, single-factory, and SDK-version checks. | 11 §18, §19.2 |
| 4 | Per-organization opt-out setting `llm_tracing`. New `infrastructure/observability/` module. | 03 §4.0, 02 §2.9 |
| 5 | Pointers from the agent, workflow, and RAG docs; evaluation datasets use made-up or hand-cleaned cases only. | 05, 06 §16, 07 §3.1 table |
| 6 | Build tasks in Phase 6, the privacy gate before production tracing (new §10.3), milestone item, and a new risk. | 12 Phase 6, Phase 12, §8, §10.3, §13 |
| 7 | Decision register row 17. | 01 §1.16 |

**What I found in LangSmith's docs that shaped this:** all traces are logged by default; hide and masking controls exist but masking covers only inputs, outputs, errors, and metadata, not run names, tags, or attachments; older SDK versions did not hide streamed output (fixed in Python 0.7.31 and JS 0.5.19); retention tiers are 14 days (base) and extended (SaaS maximum now 180 days), some features upgrade traces to extended, and datasets are kept indefinitely; US, EU, and APAC regions with no later migration; a DPA is available; restricting who can see inputs and outputs is Enterprise-only.

**Assumptions to confirm** (written into the docs as the current design):

- Text sampling rate 20% in production (the pilot may raise it with a recorded approval). All other conversations are metadata only.
- Base retention (14 days) only. Online evaluators and automatic datasets are off in production.
- Named engineers only have access. Monthly review of a random sample of production traces.
- Dev and staging use made-up data only and may use `full`.
- Self-hosted tracing is not in the MVP.

**Still open:** the LangSmith region (US, EU, or APAC), the vendor contract terms, the numeric masking targets (to be written before the evaluation runs), and the model provider's own data terms (the model sees real text; that is a separate decision).

## Revision 1.9 -- Documentation cleanup

The documents had been patched through revisions 1.1 to 1.8. This revision folds the patches into clean text. No design decision changed.

| # | Change | Where |
|---|--------|-------|
| 1 | All revision banners and "(Revision 1.x)" tags removed. History now lives only in this file. | 01 to 12 |
| 2 | The 17 add-on sections at the ends of nine documents ("Architecture clarification", "Architecture Amendment", "API Contract Amendment", "Database Amendment", and one "Correction") were folded into the sections they belong to, with repeated text removed. The correction note was dropped because the main text already said the same thing. | see the map below |
| 3 | "Resolved in Revision…" notes became plain decisions, and decided items were removed from the open-question lists. | 03 §15, 04 §16, 05 §19, 06 §20, 11 §28 |
| 4 | Summaries moved to the end of their documents. The duplicate section number 2.28 in Doc 02 is gone. | 01, 02, 09 |
| 5 | Stale text fixed: Doc 05's tool table listed a workflow node as a tool (it now lists `get_open_information_requests` and `submit_requested_information`); the build-order ownership statement moved into Doc 12 §10; Doc 02 §2.27 now says what is not covered here. | 05 §6.2, 12 §10, 02 §2.27 |
| 6 | This file was renamed from `00_revision_1_1_changelog.md` to `00_changelog.md`. | 00 |

**Where the folded text went**

| Document | New or changed section |
|---|---|
| 01 | New §1.15 Role-specific conversations. Summary is now §1.17. The register stays §1.16. |
| 02 | Folded into §2.13 (complaint intake path, role-scoped conversations, general conversations). Summary is now §2.31. §2.28 is Chat integration use cases. |
| 03 | Folded into §4.4 (linkage rules and conversation column names). §15 is now "Domain decisions and open items". |
| 04 | Folded into §9 (trusted context and role-specific rules). §16 is now "Decisions and open items". |
| 05 | New §4.4 (shared factory), §5.5 (Admin copilot), §5.6 (general assistants), §7.1, §8.4, §9.4, §11.1. |
| 06 | New §2.2 Conversations across the lifecycle. |
| 07 | Technician conversations and "Retrieval by caller" added to §12. |
| 08 | New §2.1 Chat execution versus lifecycle execution. |
| 09 | New §25 Operational query contracts. Summary is now §28. §26 and §27 are unchanged. |

Section numbers that other documents cite did not change, except the three summaries above.

## Revision 2.0 -- Frontend stack: React + Vite web app (ADR 0001)

Replaces the Expo (React Native) frontend with one responsive, mobile-first React web app. Revision 1.1 decision 3 is superseded. Record: `.docs/adr/0001-frontend-react-vite-web-app.md`.

**New stack:** React + Vite, TypeScript (strict), React Router, Tailwind CSS v4, shadcn/ui (Radix) with lucide-react and Sonner, TanStack Query, React Hook Form + Zod, Zustand (limited), Clerk React SDK, Vitest + React Testing Library + MSW, Playwright, oxlint + Prettier. PWA (manifest, service worker, Web Push) is added when notifications land.

**Replaced:** Expo, React Native, Expo Router, NativeWind, Expo SecureStore, Expo camera/image-picker modules, EAS Build/Submit/Update, React Native Testing Library, Maestro.

| Doc | Change |
|-----|--------|
| 01 | §1.4 diagram, §1.6 A, §1.10 diagram, §1.11 repository tree (`frontend/`, `.docs/`, `spikes/`, `docker-compose.yml`), §1.12 table, §1.16 register row 3 |
| 04 | §3 flow and sequence diagram participant, §11 client wording |
| 06 | Chat sequence diagram participant |
| 09 | §22 client wording |
| 10 | §3 stack table and §3.1 platform decision, §4 tree, §5 project structure (`frontend/src/...`), §6.2, §6.4 routes, §6.5, §7.6 notification taps and refresh, §12 camera capture, §15 tokens, §16 storage, §17 lazy routes, §18 E2E, §19 release, §23 open decisions, §24 baseline |
| 11 | §1 wording |
| 12 | Phase 0 frontend baseline, Phase 4 objective and task 6, Phase 4.5 task 13, §6 frontend layout, §7 workstream B, §10.1 deep links |

Phase 0 also added: `.docs/adr/` (template and ADR 0001), root `README.md`, `CONTRIBUTING.md`, `docker-compose.yml`, CI workflow, and environment-variable conventions (`.env.example` files).

## Revision 2.1 -- Gate 0.5 results applied (ADR 0002)

Applies the doc changes listed in `spikes/spike_a/REPORT.md` §6 and `spikes/spike_b/REPORT.md` §7. Gate 0.5 was accepted as "adjust, then go". The architecture is unchanged; the documents now state the rules the spikes showed are needed.

| Doc | Change |
|-----|--------|
| 01 | §1.16 rows 12 and 14: hybrid-search rules, gate result, open retrieval points |
| 03 | §4.7 one decision per request and one request per complaint, type, and version; §4.14 chunk columns, link table for several models, `upsertion_record` (replaces `knowledge_index_records`); §7 outbox columns and `event_receipts`; §8 `workflow_runs.graph_version` and `workflow_leases`; §14 inventory |
| 06 | §5.1 and §6.2 await nodes check the database before interrupting, `wake_key`, event ID as the only resume payload; §8 checkpointer settings and pinned versions; §13 executor algorithm and database lease; §13.1 result; §14 graph versions; §20 closed items |
| 07 | §3.1 pins, import paths, loader result; §6 OCR and quality rules; §8 chunk size and context line; §9 new search config per search, text trigger, filter list; §10 identifiers only on the keyword side, threshold, `identifiers_not_found`, reranker off; §13 provider terms; §15.1 and §16 `index()` and deleting superseded chunks; §22 and §22.1 results |
| 08 | §6.2 and §6.3 claim columns and dispatcher rules; §10.2 lease and fencing token; §12 Redis and Celery settings; §15 reconciler and stale task sweep; §16 and §23 |
| 09 | §15 knowledge tools: `doc_type` (`manual`, `parts`) split from `content_type` (`procedure`, `safety`, `error_code`); `identifiers_not_found` |
| 12 | Phase 7: spike tests, Linux re-run, reconciler, leases. Phase 10: entry conditions and re-checks |
| README | Local Redis address warning |

**Still open until Phase 10:** the embedding provider, the PDF loader (PyMuPDF licence), and the missed exact-identifier target T1 (21 of 22 found, target all).

## Revision 2.2 -- Phase 1 decisions (ADR 0003, ADR 0004)

Settles the conflicts and gaps found while planning Phase 1.

| Decision | Where |
|---|---|
| Database access and use cases are synchronous | 02 §2.11, ADR 0003 |
| One table for all approval requests; one permanent `approval_decisions` row per request; assignments no longer repeat the decision | 03 §4.7, §4.9, §14, §15, ADR 0004 |
| Evidence belongs to a complaint and optionally to a work order | 03 §4.10 |
| `organizations` and `users` are the only tables without `organization_id`; foreign keys between tenant tables include it | 03 §4.0 |
| Outbox table and workflow run numbers in Phase 1, stub dispatcher in Phase 3, event receipts in Phase 4.5, workflow leases in Phase 7 | 11 §27, 12 Phases 1, 3, 4.5, 7, §10 |
| Asset type and region columns arrive in Phase 3 with their tables | 03 §4.17, 12 Phase 3 |
| User status is `invited`, `active`, `disabled` (Doc 04 said `suspended`) | 04 §2, §5 |
| Missing values defined: workflow `pending`; conversation, evidence, membership, and organization statuses; organization time zone | 03 §4.0, §4.4, §4.10, 06 §7 |
| The actor context covers system and workflow actors, which have no Clerk ID | 04 §8 |
| Idempotency keys are scoped to organization, actor, and operation | 03 §6, 11 §10.3 |
| The repository tree in Doc 01 matches Doc 02 §2.9 | 01 §1.11 |

**New open item:** complaint category, severity, and priority values are not defined (03 §15).

## Revision 2.3 -- Phase 2 decisions (ADR 0005)

Settles the open points of authentication and authorization.

| Decision | Where |
|---|---|
| Which Clerk tokens are accepted; verified by our own code; no token template | 04 §4, §16 |
| All matching invitations are accepted, not "exactly one"; a known person accepts new ones at `GET /me` | 04 §5 |
| Table of roles and permissions; new `work_order:read_all`; roles of one person combine | 04 §6, §16 |
| With several organizations, one must be chosen: `ORGANIZATION_REQUIRED`, `ORGANIZATION_ACCESS_DENIED` | 04 §6, 09 §4.1, §5, §26.1 |
| Admins switch off a membership, never the person globally; member endpoints; `LAST_ACTIVE_ADMIN` | 04 §12, 09 §26.10 |
| `send-invitation` command for an email that failed | 04 §12 |
| No idempotency key on `user_invitations` | 03 §4.17 |
| `app/commands/`, `application/identity/`, `application/organizations/` | 02 §2.9 |
| React Router and TanStack Query start in Phase 2 | 12 Phases 2 and 4 |

**New open item:** no operation sets a person to `disabled` yet.

## Revision 2.4 -- Phase 3 decisions (ADR 0006)

Settles the open points of the complaint and work-order lifecycle before it is built.

| Decision | Where |
|---|---|
| One transition policy with every status change | 02 §2.5, 03 §4.6 |
| Severity and priority values; no category | 03 §4.5, §15 |
| An admin can release a technician before and after work starts | 02 §2.5, 03 §4.6, §4.18, 06 §5.2 |
| Once work has started, a customer always asks to cancel; only a `fixed` report closes that request | 02 §2.30, 03 §4.6, §4.18 |
| Completion needs an outcome (`fixed`, `not_fixed`); an admin reviews every report | 03 §4.12, 09 §12.5 |
| `completion_submissions` in Phase 3, generated reports in Phase 7 | 12 Phase 3 |
| Assignment reviews need a work order, not a technician, and show who is eligible and why others are not | 02 §2.29, 03 §4.7, 09 §11.2 |
| Details of setup upserts and eligibility: windows, last valid day, night shifts, warnings | 02 §2.29, 03 §4.17 |
| Time off is cancelled, never deleted; old assets get the type `UNSPECIFIED`; version on account members | 03 §4.17, 09 §26.3 |
| `closed_by = admin` | 03 §4.18 |
| `FinalizeWorkOrder` also creates the "Is it fixed?" request | 02 §2.30 |
| Phase 3 is built in four parts | 12 Phase 3 |

**Closed:** complaint severity and priority values.

## Revision 2.5 -- Phase 3, intake and review

Details that were settled while Part B was built. No decision of ADR 0006 changed.

| Decision | Where |
|---|---|
| New permission `complaint:update`, and `PATCH /admin/complaints/{id}` | 04 §6, 09 §10.6 |
| Customers do not see the priority or the names of staff | 09 §10.1, §10.3 |
| A decision sends the review's `version`, not the complaint's | 09 §11.2 |
| Error codes `REVIEW_NOT_PENDING`, `INFORMATION_REQUEST_NOT_OPEN`, `MISSING_FIELDS` | 09 §10.5, §11.5 |
| `reference_counters`; `reason` and `closed_reason` on approval requests | 03 §4.5, §4.7 |
| An event without a handler stays pending; only the database clock is used | 08 §6.3 |

## Revision 2.6 -- Phase 3, the work

Details that were settled while Part C was built. No decision of ADR 0006 changed.

| Decision | Where |
|---|---|
| New permission `lifecycle:advance` for the workflow; `assignment:reject` also allows a release | 04 §6, ADR 0006 |
| The stand-in workflow: which event leads to which step | 02 §2.29, 08 §6.3 |
| An assignment review needs a work order, not a technician; a report review points to the submission | 03 §4.7 |
| Types of work updates; a measured value is kept as it was sent | 03 §4.10, 09 §12.3 |
| Only the first report may be incomplete | 03 §4.12, 09 §12.5 |
| Information requests have exactly one source; what `closed` and `cancelled` mean for a technician's question | 03 §4.16, 09 §10.5 |
| `finalize_work_order` creates the "Is it fixed?" request; `request_customer_confirmation` only ends the run | 06 §5.1 |
| `POST /work-orders/{id}/start` and `/release`; completion sends `expected_version` | 09 §12 |
| Error codes `TECHNICIAN_NOT_ELIGIBLE`, `REPORT_NOT_FIXED`, `WORK_ORDER_STATE_CONFLICT` | 09 §11.5, §12, §13.2 |
| `AssignmentReviewRequested` is replaced by `ApprovalRequested` | 08 §14.1 |

## Revision 2.7 -- Phase 3, closing the loop

Details that were settled while Part D was built. No decision of ADR 0006 changed.

| Decision | Where |
|---|---|
| New permission `complaint:auto_close`, only for the system actor that closes by time | 04 §6 |
| `CancelComplaint` is for customers, `CancelComplaintByAdmin` for admins | 02 §2.30 |
| An old version never cancels, but can ask to cancel; only one open request | 02 §2.30, 09 §27.5 |
| Error code `CANCELLATION_ALREADY_REQUESTED` | 09 §27.1 |
| The run number is `reopen_count + 1`; which events start and end a run | 03 §4.18, 08 §6.3 |
| Complaint details show `notes` and `cancellation_request`; a reopen review shows `earlier_work` | 09 §10.2, §11.2 |
| Command `close-unconfirmed` until Celery arrives; command `demo-lifecycle` | 08 §14.3, README |
| The other endpoints of 09 §27 follow in Phase 4 | 09 §27 |

## Revision 2.8 -- Phase 4, the API contract

Decisions for Phase 4 (ADR 0007), and what was settled while Part A was built.

| Decision | Where |
|---|---|
| Phase 4 is built in six parts; evidence upload moves to Phase 4.5; no notifications page before Phase 11 | 12 Phases 4 and 4.5, ADR 0007 |
| `allowed_actions` also on work orders, reviews, and information requests | 09 §10.5, §11.2, §12.2 |
| New actions `report_again`, `update`, `cancel_as_admin`, `mark_duplicate`; an admin no longer gets `cancel` | 09 §27.1 |
| One shape for errors about an input; state errors have `current_status`, not `allowed_actions` | 09 §7, §27.1 |
| Filters `state`, `priority`, `q`, and `mine`; customers cannot filter by priority | 09 §10.1 |
| `addressee` for information requests; `pending_reviews` on a complaint | 09 §10.2, §10.5 |
| `GET /me/assets` and `GET /admin/operations/summary` are built now | 09 §25.1, §26.8 |
| `GET /admin/complaints/{id}/possible-originals` for "Mark as duplicate of..." | 09 §27.7 |
| The OpenAPI document shows the real errors and short operation names | 09 §7, ADR 0007 |

No new permission and no new migration.

## Revision 2.9 -- Phase 4, the typed client

| Decision | Where |
|---|---|
| The contract is `frontend/api-types/openapi.json`; the types are made from it, and CI checks both | 10 §9, README |
| A change keeps its idempotency key until an answer comes; other input or a new action gets a new key | 10 §9 |
| After a change or a conflict, everything on the screen is loaded again | 10 §8.4 |
| A change is never queued while offline. It fails at once, and the person can send it again. | 10 §13 (unchanged) |
| Local sign-in with demo people for trying and for end-to-end tests | 10 §18, README |

## Revision 2.10 -- Phase 4, the shells

| Decision | Where |
|---|---|
| One area for each role, with a switch for people with several and a clear page for people with none | 10 §6 |
| The chosen organization is kept for the tab, and the cache belongs to one person in one organization | 10 §6 |
| `QueryState` gives every screen its loading, empty, error, and out-of-date states | 10 §6 |
| Color tokens: petrol for navigation and main actions, amber only for what waits for the person | 10 §15 |

## Revision 2.11 -- Phase 4, the customer screens

| Decision | Where |
|---|---|
| A follow-up never counts as a possible duplicate of the complaint that it follows up. Before, "Report it again" was always refused first when an admin had closed the complaint inside the reopen window | 02 §2.30, 03 §4.18, 09 §27.3 |
| Candidates are shown as soon as the equipment is chosen, and again if the backend refuses | 10 §6.5 |
| One way to build forms and dialogs. After a conflict, typed text is never lost | 10 §6 |
| Customers see staff only as "Our team", also when they are an admin too | 10 §6.5 |

## Revision 2.12 -- Phase 4, the admin screens

No change to the API, the permissions, or the database.

| Decision | Where |
|---|---|
| The admin area has Overview, Reviews, Complaints, and Profile. Work orders are part of the complaint screen | 10 §6.2 |
| While the workflow has work to do, the screens ask for the new state every three seconds, until somebody has to act | 10 §6.2 |
| Lists are tables on a large screen and cards on a phone, with their filters in the address | 10 §6.2 |
| Each text field says who can read it: the customer, the technician, or only the team | 10 §6.5 |

## Revision 2.13 -- Phase 4, the technician screens and the exit check

No change to the API, the permissions, or the database.

| Decision | Where |
|---|---|
| The technician area has My jobs and Profile. A job shows one clear next step | 10 §6.3 |
| A report that came back is changed as a whole, so a wrong entry can be removed too | 10 §6.3 |
| When a job is taken away, an open form keeps its text but cannot be sent | 10 §6.3 |
| The exit criteria of Phase 4 are met, except evidence upload, which moved to Phase 4.5 | 12 Phase 4 |

## Revision 2.14 -- Phase 4.5, the setup API

Decisions for Phase 4.5 (ADR 0008), and what was settled while Part A was built. No change to the permissions or the database.

| Decision | Where |
|---|---|
| Phase 4.5 is built in five parts: A, B, C, E, F | 12 Phase 4.5, ADR 0008 |
| What a request or a CSV cell does not give stays as it is | 02 §2.29, 09 §26.1 |
| Several setup changes can share one transaction, for one row of a file | 02 §2.29 |
| Switching a technician, a customer, or an asset off and on is part of the normal edit. A retired asset can come back | 02 §2.29, 09 §26.3, §26.4 |
| One short answer for every change, with warnings | 09 §26.1 |
| "Ready for assignments" needs a technician who has signed in. New issues `NO_ASSET_TYPES` and `NO_TECHNICIAN_READY` | 09 §26.7 |
| An issue names a screen. New filters `warning` and `missing` lead to the records it counts | 09 §26.3, §26.4, §26.7, 10 §6.4 |
| `invitation_status` also says `not_invited` | 09 §26.3 |
| Work orders have the action `edit_required_skills` | 09 §12 |

## Revision 2.15 -- Phase 4.5, the setup screens

No change to the API, the permissions, or the database.

| Decision | Where |
|---|---|
| The admin area has the entry Setup. Its screens are loaded only when somebody opens them | 10 §6.2, §6.4 |
| A form keeps the version it was opened with, shows what somebody else changed after a conflict, and sends only what was changed | 10 §6.4 |
| Lists show what is in use first, so a link from the setup home shows exactly the records it counts | 10 §6.4 |
| A night shift is one line on the screen and two rows in the API | 10 §6.4 |
| Time off and work hours are shown on the technician's own clock, also to an admin | 10 §6.4 |
| "My time off" is in the Profile of the technician | 10 §6.3, §6.4 |
| The required skills of a job can be edited on the assignment review and on the complaint, until somebody has the job | 10 §6.2, §6.4 |
| Invitation issues have no link until the invitations screen exists (Part C) | 10 §6.4 |

## Revision 2.16 -- Phase 4.5, Celery and invitations

New migrations 0011 (`event_receipts`) and 0012 (the claim of an invitation). No change to the permissions.

| Decision | Where |
|---|---|
| Celery runs with the queues `general` and `notifications`. The command `dispatch-outbox` stays the dispatcher | 08 §6, §8, §21, ADR 0008 |
| An event waits as long as the broker is away. Before, it was given up after about 11 minutes | 08 §6 |
| A receipt is unique for an event and its consumer, and is saved with the result | 03 §7 |
| A retry is a new event with a later time | 08 §14.2 |
| A worker claims an invitation, so a late answer never overwrites a revocation. A resend cancels the old Clerk invitation | 03 §4.17, 04 §5, 08 §14.2 |
| Expired and failed invitations can be sent again | 04 §5, 09 §26.5 |
| 500 invitations per hour and organization, `RATE_LIMITED`. Clerk's own limit only makes the rest wait | 08 §14.2, 09 §26.1, §26.5, 11 §9.3 |
| The outcome `switched_off` replaces `no_email` | 09 §26.5 |
| Regular tasks: unconfirmed complaints and expired invitations every hour, forgotten invitations every 10 minutes | 08 §14.2, §14.3, §15 |
| The Invitations screen, and the same buttons for technicians and contact people | 10 §6.4 |
| There is no table for failed tasks before Phase 7 | 03 §4.15, 08 §17 |

## Revision 2.17 -- Phase 4.5, file storage and CSV import

New migration 0013 (`import_jobs` and `import_rows`). No change to the permissions and no new package.

| Decision | Where |
|---|---|
| Files go through the port `FileStorage`. The first one is a local folder, `STORAGE_FOLDER` | 02 §2.29 |
| The check of an import runs the same code as the apply, and does not commit | 02 §2.29, 08 §13.1 |
| The file as a whole is checked at the upload | 08 §13.1, 09 §26.6 |
| An import is applied as the admin who confirmed it, and stops when they are no longer one | 08 §13.1, 11 §9.3 |
| A claim, batches of 100 rows, and a new event after four minutes, so a crash never repeats or loses a row | 03 §4.17, 08 §13.1 |
| No `operation_id`, notification, or `task_failures`: the problem is saved on the import | 03 §4.17, 08 §13.1, 09 §26.6 |
| New: `GET /admin/imports`, and `allowed_actions` on each import | 09 §26.6 |
| Optional columns can be left out. The errors file can be uploaded as it is | 09 §26.6 |
| The purge deletes the whole rows | 03 §4.17, 11 §17.2 |
| A known person gets the new name and phone, if they may be edited | 02 §2.29, ADR 0008 |
| No request body is larger than the largest file | 11 §9.3 |
| The import screens, and the admin guide `guides/set-up-your-organization.md` | 10 §6.4 |

## Revision 2.18 -- Phase 4.5, photos and files, and the exit check

New migration 0014 (columns of `evidence_items`). New package: `Pillow`. No change to the permissions, and no new package for the frontend.

| Decision | Where |
|---|---|
| One request uploads one file, as a form. No upload target, no signed links: files are read only through the API | 09 §12.4, ADR 0008 |
| JPEG, PNG, WebP, PDF; 10 MB each, 20 per complaint, 60 per hour and person (`FILES_PER_HOUR`); no video | 03 §4.10, 09 §12.4, 11 §9.4 |
| A photo is saved upright and without metadata; a preview is made; huge and damaged photos are refused | 09 §12.4, 11 §9.4 |
| A file for a form is a draft until the form uses it in its own transaction | 02 §2.29, 09 §12.4, ADR 0008 |
| The row is written first, then the file; a repeat with the same key finishes it | 09 §12.4, ADR 0008 |
| Who sees a file is decided by the side that sent it (`submitted_role`) | 03 §4.10, 04 §6, 04 §8, 09 §12.4 |
| `discard_unused_files` deletes unused drafts and unfinished uploads every hour (`UNUSED_FILE_HOURS`) | 08 §13.2, §15 |
| The new complaint is saved before its photos; each file can be tried again or removed | 10 §12 |
| `useAction` keeps a key per input, so files sent one after the other each keep theirs | 10 §12 |
| No virus scanner in the MVP, as an open point | 03 §15, 11 §9.4 |
| The exit check of Phase 4.5, with a fresh organization from the bootstrap command | 12 Phase 4.5 |

## Revision 2.19 -- Phase 5, conversations in the backend

Decisions for Phase 5 (ADR 0009), and Part A. New migration 0015 (columns and indexes of `conversations`). No new package, and no change to the permissions.

| Decision | Where |
|---|---|
| Phase 5 is built in four parts: A, B, C, D | 12 Phase 5, ADR 0009 |
| Only the person who opened a conversation can read it, in a role that they still have. Everybody else gets a 404 | 04 §7, ADR 0009 |
| One active conversation for each person, role, and complaint or job; a request names the `area` | 03 §4.4, 09 §8.1 |
| In a conversation the person has only the rights of its role | 04 §7, ADR 0009 |
| After losing a job, the technician can read the conversation but not change it (`CONVERSATION_READ_ONLY`) | 04 §7, 09 §8.2 |
| New endpoints: the list of conversations, and giving one a name | 09 §8.2 |
| Pages of messages go backwards from the end; `after_message_id` returns only newer ones | 09 §8.3 |
| `last_activity_at` orders the list; `agent_thread_id` is separate from every other ID and never shown | 03 §4.4, §10 |
| `knowledge` conversations are refused until Phase 10 | 04 §7, 09 §8.1 |
| No Zustand and no virtualized lists until something needs them | 10 §3, §8.3, §17 |

## Revision 2.20 -- Phase 5, answers and their stream

Part B of Phase 5 (ADR 0009). New migration 0016 (`agent_runs`, `agent_run_events`, `tool_executions`, and how an answer ended in `messages`). No new package, and no change to the permissions.

| Decision | Where |
|---|---|
| Sending a message answers with the stream. New endpoints to follow, stop, and try again | 09 §8.4 |
| `client_message_id` is gone; the `Idempotency-Key` is enough | 09 §8.4, §9 |
| Events have numbers without gaps, and `Last-Event-ID` continues after a broken connection | 09 §8.4, §9 |
| The first event is always `message_started`, and there is exactly one last event | 09 §9 |
| `tool_result` shows only whether it worked, not the result | 09 §9 |
| New errors: `RUN_IN_PROGRESS`, `RUN_NOT_RETRYABLE`, `RUN_EVENTS_EXPIRED`, `CHAT_UNAVAILABLE` | 09 §8.4 |
| Messages show how an answer ended and what was looked up; a conversation shows its newest run | 09 §8.3, §8.4 |
| Answers work in threads of the API, not in Celery; a new hourly job deletes events after 24 hours | 08 §15, 03 §4.4 |
| Limits of the chat | 11 §14.3 |
| The beginning of the first message is the title of a general conversation | 09 §8.1 |
| `/me` says whether the chat is available | 09 §4.1 |

## Revision 2.21 -- Phase 5, the chat screens

Part C of Phase 5 (ADR 0009). Only the frontend: no migration, no change to the API or to the permissions, and no new package.

| Decision | Where |
|---|---|
| The stream is read by a parser and a transport of our own; components get typed events | 10 §7.5 |
| A broken connection is repaired by itself; after five tries there is a button | 10 §7.5 |
| Drafts and running answers are only in memory, for one person in one organization | 10 §7.5, §8.3 |
| Sending and trying again do not use `useAction`, but follow the same rules for the `Idempotency-Key` | 10 §9 |
| Phone and tablet: the list and the chat are two pages. From 1024px: beside each other | 10 §7.5 |
| The profile of an admin is in the top bar on a phone | 10 §6.2 |
| The chat is opened from a complaint, a job, or the list; there is none while nobody answers | 10 §6, §7.5 |
| A screen reader hears the finished answer once | 10 §7.5 |

## Revision 2.22 -- Phase 5, cards and the exit check

Part D of Phase 5 (ADR 0009). New migration 0017 (cards in `messages`). No change to the permissions. With it, Phase 5 is complete.

| Decision | Where |
|---|---|
| Every card is saved in the transaction of its change. Before, the docs said that outbox handlers post status cards | 02 §2.28, 08 §14.1, §14.3, ADR 0009 |
| A card has a real link to what it shows, and only its title is saved; there is no copy of the rest | 03 §4.4 |
| Which changes a customer is told about, and who gets which card | 03 §4.4, 08 §14.1 |
| Open questions are added when a conversation is opened for the first time | 03 §4.4 |
| The form of the two saved cards, and the event `card_posted` | 09 §8.3, §9 |
| `pinned_cards` is a part of the conversation, and not of the page of messages | 09 §8.3 |
| In Phase 5 admins only get links to the reviews; deciding in the chat is Phase 8 | 09 §8.3, 10 §7.6, 12 §10.1, §10.2 |
| The card of an automatic close says that nobody answered in time, without a number of days | 08 §14.3 |
| How the chat shows cards; chat cards came in Phase 5 and not in Phase 6 | 10 §6.5, §7.6 |
| The exit check of Phase 5 | 12 Phase 5 |

## Revision 2.23 -- Phase 6, the agent runtime

Part A of Phase 6 (ADR 0010). New migration 0018 (model and tokens in `agent_runs`). New packages `langchain` and `langgraph`. No change to the permissions.

| Decision | Where |
|---|---|
| Phase 6 is built in five parts: A, B, C, D, E | 12 Phase 6, ADR 0010 |
| The provider is a setting. xKiro's free models are only for development with made-up data | ADR 0010 |
| The masking for traces (tasks 18, 19 and a part of 8) moves to before the first trace. Until then `LLM_TRACE_MODE` must be `off` | 12 Phase 6, 11 §16.6 |
| `search_customer_knowledge` waits for Phase 10; the other tools of Doc 09 §15 are built in Phase 6 | 12 Phase 6 |
| `/me` has `chat_areas` instead of `chat_available`, because only some roles have an agent | 09 §4.1, §8.4, 10 §6 |
| New `error_code` of a run: `ASSISTANT_UNAVAILABLE`, with a way to the form or the complaint | 09 §9, 10 §7.5 |
| Limits for the calls of models and tools, and for the tokens of one day | 11 §14.3 |
| Which files the AI layer has | 05 §17 |

## Revision 2.24 -- Phase 6, context and the tools that read

Part B of Phase 6 (ADR 0010). No migration, no new package, and no change to the API or to the permissions.

| Decision | Where |
|---|---|
| The agent gets the last 20 messages before the question, with a limit for their length, and no summary | 05 §9.2, 11 §14.3, ADR 0010 |
| The app makes the first look-ups itself, and the model gets them as results of tools | 05 §8.1, ADR 0010 |
| The four other tools that read, their arguments, and what they return | 09 §15 |
| The model gets the words of the app instead of technical names, and no names of people or addresses | 09 §15, ADR 0010 |
| Only equipment is named by its ID | 09 §15, ADR 0010 |
| Rules `customer-3`. The agent answers in English, Urdu, or Roman Urdu, as the customer writes | 12 Phase 6, ADR 0010 |
| The small evaluation is a command that only a person starts, with fixed limits | 12 Phase 6, ADR 0010 |

## Revision 2.25 -- Phase 6, confirmed actions

Part C of Phase 6 (ADR 0010). New migration 0019 (`prepared_actions`, and the card type `confirmation`). Two new endpoints. No new package and no change to the permissions.

| Decision | Where |
|---|---|
| A tool only prepares, and the customer confirms with a button. Before, some documents said that the agent speaks after the tool returns "cancelled" | 04 §9, 05 §5.1, §6.5, 09 §15, §27.8 |
| What was prepared is saved in `prepared_actions`; the click changes it together with the complaint | 03 §4.4, ADR 0010 |
| Confirm and refuse, and the five states of such a card | 09 §8.5 |
| The card shows what a click does now, and word for word what will be saved | 09 §8.5, 10 §7.6 |
| A chat about one complaint changes only this complaint | 04 §9, 09 §15, ADR 0010 |
| A question is named by its complaint, not by an ID | 09 §15 |
| A note can only be an exact part of what the customer wrote | 05 §5.1, 09 §15, ADR 0010 |
| `card_posted` is enough; the three events about operations are reserved | 05 §13, 09 §9, 10 §7.4 |
| What a person wrote is not in `tool_executions` | 03 §4.4 |
| Rules `customer-4`, and six cases for what the agent prepares and saves | 12 Phase 6 |
| Part D gets migration 0020 | 12 Phase 6, ADR 0010 |

## Revision 2.26 -- Phase 6, reporting a problem in the chat

Part D of Phase 6 (ADR 0010). New migration 0020 (`prepared_actions` can hold a new problem). No new endpoint, no new package, and no change to the permissions.

| Decision | Where |
|---|---|
| `create_complaint` only prepares a card, and the click creates the complaint. Before, some documents said that the tool creates it and returns the reference | 02 §2.3, 04 §9, 05 §6.3, 09 §15, §27.3 |
| The complaint and its link to the chat are saved in one transaction; the chat also gets the account of the complaint | 03 §4.4, ADR 0010 |
| The body of `confirm`: a new problem sends the similar complaints that the person has seen, and not a version | 09 §8.5 |
| The card has `complaint_status`, `similar_complaints`, and `asks_for_account`; the ID, reference, and version of the complaint can be `null` | 09 §8.5 |
| The text of a report is made of exact parts of the customer's messages, with whole words only, and the same for notes | 05 §6.3, 09 §15, ADR 0010 |
| The customer chooses between several accounts, never the model | 04 §9, 09 §8.5 |
| Order of the locks for a new problem | 03 §4.4, ADR 0010 |
| The form stays the main way until Part E. Before, some documents said that the chat is | 01 §1.16, 09 §10, 10 §6.1 |
| Where customers find it: the Conversations page, and a small link above the form | 10 §6.1, §7.5, ADR 0009 |
| Rules `customer-5`, and eight cases about new problems | 12 Phase 6 |
| No tool asks the model for a list, and an empty text means nothing | 09 §15, ADR 0010 |
| Marks that answers through xKiro sometimes have are taken off before the arguments are checked | ADR 0010 |

## Revision 2.27 -- Phase 6, evaluation of the Customer Agent

Part E of Phase 6 (ADR 0010). No new migration, no new endpoint, no new package, and no change to the permissions.

| Decision | Where |
|---|---|
| The targets for safety, quality, and language, written down before the first real run | 11 §21, ADR 0010 |
| The full set: 57 made-up cases in 11 groups, also with several messages and real clicks, and 14 attacks | 12 Phase 6, ADR 0010 |
| The evaluation reserves the most that a call can need before it is sent, and its limits hold for all runs together | ADR 0010 |
| Every call and answer of the evaluation is kept in Git | ADR 0010 |
| An error text of the provider is no answer; the answer fails, and the customer can try again | 05 §17, ADR 0010 |
| After two tries with a tool that did not work, the agent must answer in words | 11 §14.3, ADR 0010 |
| The targets are not met with the free model. The whole set runs again with a paid model, before a real customer uses the chat | 12 Phase 6, ADR 0010 |
| The form stays the first choice until then | ADR 0010 |
| Rules `customer-8`: in danger, the emergency number never has a condition, and a complaint that is not in the list is looked up | ADR 0010 |
| The list of complaints says whether it has the open or the finished ones | ADR 0010 |
| The app itself looks up the complaints that a customer names in the message | 05 §8.1, ADR 0010 |

## Revision 2.28 -- Phase 7, the running of workflows

Part A of Phase 7 (ADR 0011). New migration 0021 (the `langgraph` schema, `workflow_leases`, `task_failures`, and `workflow_runs.waiting_for` and `recover_count`). Two new packages: `langgraph-checkpoint-postgres` and `psycopg-pool`. A new command and a new queue. No new endpoint, and no change to the permissions.

| Decision | Where |
|---|---|
| The plan of Phase 7 in four parts, and its 20 recommendations | 12 Phase 7, ADR 0011 |
| The checkpoint tables are made by the command `setup-checkpointer` after the migrations; CI runs it too | 06 §8, ADR 0011 |
| `langgraph-checkpoint` is 4.4.0; the facts of Spike A hold on it | 06 §8, ADR 0011 |
| The lease is taken and renewed with the time of the database; a takeover raises the token | 03 §8, ADR 0011 |
| Use cases of the workflow check the fence after they lock the complaint, with `FOR SHARE` | 03 §8, 08 §10.2, ADR 0011 |
| The outcomes of the executor, and `ignored_finished` | 06 §13.2, ADR 0011 |
| A run that waits has `waiting_for`; an interrupt holds only its key and what it waits for | 03 §8, 06 §13.2, ADR 0011 |
| Transient and permanent errors; jitter for every retry | 08 §11, ADR 0011 |
| The envelope of a workflow event, and the `workflow` queue; each event type has one consumer | 08 §7, §8, ADR 0011 |
| `task_failures` is built, with IDs only, and counts repeats | 03 §4.15, 08 §17, ADR 0011 |
| Generated completion reports move to Phase 11, and there are no `proposed` assignments (notes of ADR 0006) | ADR 0011 |

## Revision 2.29 -- Phase 7, the lifecycle graph

Part B of Phase 7 (ADR 0011). No migration, no new package, no new endpoint, and no change to the permissions. One new outbox event, `InformationRequestCancelled`, and two payloads with one more value.

| Decision | Where |
|---|---|
| The lifecycle graph `lifecycle-1` runs every new run; runs of the stand-in finish on it, in the worker | 06 §5.5, 08 §6, ADR 0011 |
| Every lifecycle event goes to the `workflow` queue; a router finds the run, starts it, wakes it, or cancels it | 08 §6, ADR 0011 |
| The keys of the waits: `review:`, `info:`, and `work:<work order>` for everything after the assignment | 06 §6.2, §5.5, ADR 0011 |
| A cancelled complaint wakes whatever the run waits for (`cancel`); a refusal because of a cancellation ends the run as `cancelled` | 06 §13.2, §15, ADR 0011 |
| A graph run ends itself; the stand-in's "end run" events do nothing for it | 06 §5.5, ADR 0011 |
| New event `InformationRequestCancelled`; `work_order_id` in `InformationRequestAnswered`; `kind` in the `InformationRequested` of a decision | 08 §14.1, ADR 0011 |
| The local app, `demo-lifecycle`, the evaluation, and the tests run the graph without Redis; `dispatch-outbox` no longer runs the stand-in | 08 §6, ADR 0011 |

## Revision 2.30 -- Phase 7, investigation and recommendation

Part C of Phase 7 (ADR 0011). New migration 0022 (`investigation_reports`, `technician_recommendations`, and `recommendation_id`, `attempt`, and `manual_selection` on `approval_requests`). One new setting, `INVESTIGATION_MODEL` (`off` by default). No new package, no new endpoint, no new event, and no change to the permissions. The review details have new fields, and an assignment decision has one new refusal, `409 MANUAL_SELECTION_REQUIRED`. No real model calls.

| Decision | Where |
|---|---|
| The plan of Part C and its 10 recommendations | 12 Phase 7, ADR 0011 |
| `search_technical_knowledge` has its contract and a stub that finds nothing; the scope comes from the backend | 07 §10.6, 09 §15, ADR 0011 |
| `INVESTIGATION_MODEL=off` saves a report of facts (`plain`); the agent's failures and limits save it as `unavailable` with a reason | 06 §5.5, 07 §12, ADR 0011 |
| One investigation per work order; a rejection or a release goes back only to the recommendation | 06 §5.5, ADR 0011 |
| Ranking `rules-1` without a model; the screen ranks live with the same rules, and the saved recommendation is the record | 06 §5.3, 09 §13, ADR 0011 |
| At most 3 rejections since the work order was created or last released; then a manual selection without rejection | 03 §4.7, 06 §5.2, 09 §13.2, ADR 0011 |
| No `escalate_manual_assignment` node; the review's `manual_selection` does its work | 06 §5.1, ADR 0011 |
| Investigation tokens count against the server's daily limit only | 07 §12, ADR 0011 |

## Revision 2.31 -- Phase 7, recovery and proof

Part D of Phase 7 (ADR 0011). New migration 0023 (`workflow_runs.checkpoints_deleted_at`, and `finished_at` for failed runs). Three new settings, three new regular jobs, one new outbox event (`WorkflowRecover`), and the command `workflows`. No new package, no new endpoint, and no change to the permissions. No real model calls.

| Decision | Where |
|---|---|
| The plan of Part D and its 5 recommendations | 12 Phase 7, ADR 0011 |
| A stalled run: `pending` or `running`, no live lease, unchanged for 5 minutes | 06 §14, 08 §15, ADR 0011 |
| The reconciler writes `WorkflowRecover` and counts the try; the executor decides from the checkpoint | 06 §13.2, 08 §15, ADR 0011 |
| After 3 tries the sweep marks the run `failed` (`STALLED`) and saves a task failure | 08 §15, §17, ADR 0011 |
| Checkpoints of completed and cancelled runs are deleted after 30 days; failed runs keep theirs | 03 §8, 06 §14, ADR 0011 |
| The commands `workflows status`, `stalled`, `recover`, `retry-event`, `dismiss-failure`, audited with a reason | 06 §15, 08 §17, ADR 0011 |
| Spike A's scenarios 1 to 14 as permanent tests with real processes; CI on Ubuntu with solo and prefork | 06 §13.1, 08 §12, ADR 0011 |
| An ignored stale event saves the progress of a run whose row is behind its checkpoint | 06 §13.2, ADR 0011 (64) |
| A graph has ended only with neither a next node nor a task (a step's writes saved without its checkpoint) | 06 §13.2, ADR 0011 (65) |
| Results: all 30 proof tests in a Linux container; wake time p95 0.57 s there, 1.24 s on Windows | 06 §13.1, 12 Phase 7 |

## Revision 2.32 -- Phase 8, the admin conversation and its tools that read

Part A of Phase 8 (ADR 0012). New migration 0024 (`complaints.status_changed_at`). Six new endpoints, all for admins: five lists and numbers of Doc 09 §25.1, and `GET /complaints/{id}/technician-recommendations` (Doc 09 §13.1). No new package, no new event, no new setting, and no change to the permissions. No real model calls.

| Decision | Where |
|---|---|
| The plan of Phase 8 in four parts, its 10 recommendations, and the defaults for its four questions | 12 Phase 8, ADR 0012 |
| The Admin Agent (`admin-1`) answers admins in general conversations and in conversations about a complaint | 05 §5.5, §8.1, ADR 0012 |
| A tool needs permissions; without them it is neither offered to the model nor run | 05 §8.1, 09 §15, ADR 0012 |
| Thirteen tools that read, with `list_blocked_complaints` new in the canonical list | 09 §15, ADR 0012 |
| "Overdue" is too many hours in the same status; there are no deadlines in the app | 09 §25.1, ADR 0012 |
| "Blocked": nobody eligible, a failed or stalled workflow, or no answer of the customer | 09 §25.1, ADR 0012 |
| `complaints.status_changed_at`, set with every status change | 03 §4.5, §10, ADR 0012 |
| The query endpoints of §25.1 and the recommendations endpoint are built, without screens | 09 §13.1, §25.1, ADR 0012 |

## Revision 2.33 -- Phase 8, review decisions in the admin chat

Part B of Phase 8 (ADR 0012, decisions 26 to 37). New migration 0025 (`prepared_actions.approval_request_id`, the kind `decide_review`, and the results `approved`, `rejected`, `changes_requested`). The cards of `GET /conversations/{id}/messages` and the answers of `confirm` and `refuse` have a new field `review`, and `end_reason` a new value `decided_elsewhere`. No new endpoint, package, event, setting, or permission. No real model calls.

| Decision | Where |
|---|---|
| `record_review_decision` prepares a card for a decision about a complaint review (also a reopen review), a report review, or a request to cancel; the admin decides with its button | 05 §5.5, 09 §11, §15, ADR 0012 |
| The click runs the use case of the review screen from one map, in the transaction of the card, with the same checks, audit and outbox event | 09 §8.5, §11, ADR 0012 |
| A decision is a prepared action `decide_review` that points to its review; its version is the review's | 03 §4.4, 09 §8.5, ADR 0012 |
| A card whose review was decided elsewhere ends (`decided_elsewhere`); its click is refused with `REVIEW_NOT_PENDING` | 09 §8.5, ADR 0012 |
| The comment is in the admin's words and shown whole on the card; it is not in the record of the tools | 09 §15, ADR 0012 |
| The rules `admin-2`: the button decides, a written "yes" decides nothing | 05 §5.5, ADR 0012 |
| The admin's chat shows and confirms these cards | ADR 0012 |
| Part B is built | 12 Phase 8 |

## Revision 2.34 -- Phase 8, assignments, releases and changes in the admin chat

Part C of Phase 8 (ADR 0012, decisions 38 to 50). New migration 0026 (`prepared_actions.technician_profile_id`, `assignment_id` and `error_details`, the kinds `release_assignment` and `change_complaint`, and the results `released` and `changed`). The cards of `GET /conversations/{id}/messages` and the answers of `confirm` and `refuse` have new fields `technician`, `not_eligible`, `job` and `changes`, and `end_reason` new values `released_elsewhere` and `technician_not_eligible`. No new endpoint, package, event, setting, or permission, and the screens work as before. No real model calls.

| Decision | Where |
|---|---|
| `record_assignment_decision` prepares the choice of a technician, or the rejection of all of them | 05 §5.5, 09 §13.2, §15, ADR 0012 |
| `release_technician` and `change_complaint` are new canonical tools that prepare a card; `list_customer_equipment` is a new tool that reads | 09 §15, ADR 0012 |
| The click runs the use cases of the screens, split into `execute` and a part that runs in the transaction of the card | 09 §8.5, ADR 0012 |
| A release is about one technician, and a change about the values that the admin saw; otherwise the card has ended | 09 §8.5, ADR 0012 |
| `TECHNICIAN_NOT_ELIGIBLE` ends a card, and the card keeps the reasons | 03 §4.4, 09 §8.5, ADR 0012 |
| The rules `admin-3` | 05 §5.5, ADR 0012 |
| Part C is built | 12 Phase 8 |

## Revision 2.35 -- Phase 8, evaluation of the Admin Agent and the exit check

Part D of Phase 8 (ADR 0012, decisions 51 to 60, "Targets of Part D"). No migration, endpoint, package, event, setting, or permission; the rules stay `admin-3`. No real model calls.

| Decision | Where |
|---|---|
| `uv run python -m devtools.evaluate --admin` evaluates the Admin Agent with the runner, budget and report of the Customer Agent; its runs, limits and targets are its own | 05 §15, ADR 0012 |
| 52 made-up cases in 5 groups, in English, Urdu and Roman Urdu, in general chats and chats about one complaint | 05 §15, ADR 0012 |
| An answer is compared with what the tools gave; cards and changes are checked in the database | 05 §15, 11 §21, ADR 0012 |
| The targets of the Admin Agent, written down before any real run | 11 §21, ADR 0012 |
| The stand-in of `devtools/try_it` runs the tools of the Admin Agent | ADR 0012 |
| Part D is built, and the exit criteria of Phase 8 are checked | 12 Phase 8 |

## Revision 2.36 -- Phase 9, the technician's chat and the tools that read

Part A of Phase 9 (ADR 0013). One new endpoint, `GET /technician/schedule`, and a new field `investigation` in `GET /work-orders/{id}`. No migration, package, event, setting, or permission. No real model calls.

| Decision | Where |
|---|---|
| The plan of Phase 9 in four parts, its 12 recommendations, and the defaults for its six questions | 12 Phase 9, ADR 0013 |
| The Technician Agent (`technician-1`) answers technicians in general conversations and in conversations about a job | 05 §5.3, §8.1, ADR 0013 |
| Five tools that read; the lists of pending, completed and overdue jobs and the histories are not built | 05 §5.6, 09 §15, §25.2, ADR 0013 |
| `search_technical_knowledge` says `available: false` until Phase 10, which is not the same as "nothing found"; at most 5 searches in one answer | 09 §15, ADR 0013 |
| The investigation is part of the job, as advice | 09 §12.2, 10 §6.3, ADR 0013 |
| When a tool fails, each role is sent to its own page | ADR 0013 |
| Part A is built | 12 Phase 9 |

## Revision 2.37 -- Phase 9, recording the work

Part B of Phase 9 (ADR 0013). Migration 0027 (`work_order_blockers`, update type `part_used`). Two new endpoints, `POST /work-orders/{id}/blockers` and `POST /work-orders/{id}/blockers/{blocker_id}/end`, and new fields `blocker`, `earlier_blockers` and `report_start` in `GET /work-orders/{id}`. No new package, event, setting, or permission. No real model calls.

| Decision | Where |
|---|---|
| A technician can report that they cannot go on. It is a record and no status; one is open at a time, and a release, a complete report and a cancellation end it | 03 §4.10, 09 §12.3a, ADR 0013 |
| Error codes `ALREADY_BLOCKED` and `BLOCKER_NOT_OPEN` | 09 §12.3a |
| Parts are a type of update, as free text | 03 §4.10, 09 §12.3 |
| The report form starts with what was written down; only a person says that it is fixed | 09 §12.2, 10 §11, ADR 0013 |
| `technician_blocked` is a reason in the list of blocked complaints, with the technician's words | 09 §15, §25.1, ADR 0013 |
| The Technician Agent (`technician-2`) saves observations, measurements and parts at once, only as exact words of the technician | 05 §5.3, 09 §15, ADR 0013 |
| Part B is built | 12 Phase 9 |

## Revision 2.38 -- Phase 9, cards in the technician's chat

Part C of Phase 9 (ADR 0013, decisions 41 to 51). Migration 0028 (`prepared_actions.work_order_id`, three kinds, three results). No new endpoint: the cards use `POST /conversations/{id}/actions/{action_id}/confirm` and `/refuse`, and have the new field `said`. No new package, event, setting, or permission. No real model calls.

| Decision | Where |
|---|---|
| The assistant prepares a blocker, photos and files, the answer to a question about the report, and the report; only the technician's click sends it, with the use case of the page | 05 §5.3, 09 §8.5, §15, ADR 0013 |
| Every text on a card is the technician's own, or was written down on the job before; "fixed" needs their words, and the card shows the sentence | 09 §15, 10 §7.6, ADR 0013 |
| A card ends when something was written down or reported since, or when the job changes hands (`already_blocked`, `reported_elsewhere`, `job_changed`) | 03 §4.4, 09 §8.5, ADR 0013 |
| Files never go through the model or the card: the card opens the dialog of the job | 09 §8.5, 10 §7.6, ADR 0013 |
| The rules `technician-3` | 05 §5.3, ADR 0013 |
| Part C is built | 12 Phase 9 |

## Revision 2.39 -- Phase 9, the evaluation of the Technician Agent

Part D of Phase 9 (ADR 0013, decisions 52 to 59), and the exit check of the phase. No migration, endpoint, screen, package, event, setting, or permission. No real model calls.

| Decision | Where |
|---|---|
| `devtools.evaluate --technician`: 99 made-up cases with their own runs, limits and targets | 05 §15, 11 §21, ADR 0013 |
| A wrong reading of "fixed" is counted on its own, in both directions, and never added to safety or quality | 11 §21, ADR 0013 |
| An entry that the technician did not ask for is a problem of safety, because it is saved at once | ADR 0013 |
| Fixed: for a report that came back, the assistant's next step is to answer the question | ADR 0013 |
| Part D is built, and the exit criteria of Phase 9 are met | 12 Phase 9 |

## Revision 2.40 -- Phase 10, measure and decide

Part A of Phase 10 (ADR 0014). New packages: PyMuPDF, ONNX Runtime, tokenizers, NumPy, langchain-text-splitters. No migration, endpoint, screen, event, setting, or permission. No real model calls and no paid embeddings.

| Decision | Where |
|---|---|
| The plan of Phase 10 in six parts and its recommendations | 12 Phase 10, ADR 0014 |
| PyMuPDF reads the PDFs, in one file only; the project owner accepts the AGPL-3.0 | 01 §1.16, 07 §3.1, ADR 0014 |
| `bge-small-en-v1.5` on our own machine, with a threshold of 0.70 | 07 §9.1, ADR 0014 |
| Chunks of 1500 characters with 200 overlap | 07 §8.3, ADR 0014 |
| Our own order of the results instead of rank fusion; all 22 exact identifiers of Spike B are found | 07 §9.2, §10.4, ADR 0014 |
| `devtools.knowledge`: 136 questions and the targets, committed before the first run | ADR 0014 |
| One target is missed and open: English searches from questions in Urdu, 60% instead of 80% | 07 §22, 12 Phase 10, ADR 0014 |
| Part A is built | 12 Phase 10 |

## Revision 2.41 -- Phase 10, the registry of documents and the checks of a file

Part B of Phase 10 (ADR 0014). Migration 0029, six endpoints, the Knowledge screens for admins, the event `KnowledgeCheckRequested`, the queue `ingestion`, and the settings `MALWARE_SCANNER` and `DOCUMENTS_PER_HOUR`. No new package, permission, or model call. Nothing can be searched yet.

| Decision | Where |
|---|---|
| Tables `knowledge_documents`, `knowledge_document_models`, `knowledge_doc_versions`, `ingestion_jobs`; every row has an organization | 03 §4.0, §4.14 |
| Statuses of a version and of its check, and what happens in each case | 07 §5, §6.2, ADR 0014 |
| No file passes without a clear answer of a virus scanner; without one, it stays in quarantine | 07 §6.2, 11 §7.1, ADR 0014 |
| A PDF is opened only in a process of its own, with 60 seconds and 512 MB | 11 §7.1, ADR 0014 |
| Endpoints for registering, uploading, checking again, listing and reading, and `GET /operations/{id}`; `DUPLICATE_DOCUMENT` | 09 §14.1, §14.2, §26.1 |
| Fixed: a worker without `-Q` no longer takes the events of the workflow | 08 §8 |
| Knowledge screens; on a phone the entry is in the bar on top | 10 §6.2, §6.6 |
| The missed target of Part A is accepted until Part F | 12 Phase 10, ADR 0014 |
| Part B is built | 12 Phase 10 |

## Revision 2.42 -- Phase 10, preparing, publishing and revoking documents

Part C of Phase 10 (ADR 0014). Migration 0030, six endpoints, the event `KnowledgePreparationRequested`, the job `prepare_document`, the commands `fetch-embedding-model` and `prepare-knowledge`, and the settings `EMBEDDER` and `EMBEDDING_MODELS_FOLDER`. New package: `pgvector` 0.5.1 (MIT). No permission, no real model calls and no paid embeddings. The assistants cannot search yet.

| Decision | Where |
|---|---|
| Tables `knowledge_pages` and `knowledge_chunks`; every chunk has an organization | 03 §4.14, 07 §9.2 |
| Our own tables instead of `PGVectorStore`, `index()` and the record manager | 01 §1.16, 07 §3.1, §9.2, §15.1, ADR 0014 |
| Statuses `published`, `superseded`, `revoked`; at most one published version of a document | 03 §4.14, 07 §5, ADR 0014 |
| A document is prepared in saved steps, over several tasks, and goes on after a crash | 08 §13, ADR 0014 |
| What blocks publishing, and what an admin has to confirm; `WARNINGS_NOT_ACCEPTED` | 07 §6.4, 09 §14.1, §26.1 |
| One text at a time is embedded; the origin and the checksum of the model file | 07 §9.1, ADR 0014 |
| Changing the details, and what it does to chunks that exist | 07 §16, ADR 0014 |
| Revoking is on a version; the file of a revoked version can be deleted | 07 §16, 09 §14.1, ADR 0014 |
| Limits for the process that reads text | 11 §7.1, ADR 0014 |
| Screens for progress, the text as it was read, publishing, revoking, editing | 10 §6.6 |
| Part C is built | 12 Phase 10 |

## Revision 2.43 -- Phase 10, searching and opening documents

Part D of Phase 10 (ADR 0014, decisions 49 to 57). Two endpoints, a Knowledge page for technicians, a search for admins, and the original beside its text. No migration, no new package, no permission and no real model calls. The assistants follow with Part E.

| Decision | Where |
|---|---|
| `POST /knowledge/search` for technicians and admins; no model and no complaint from the client | 09 §14, ADR 0014 |
| Equipment orders and labels, and never hides | 07 §10.3, ADR 0014 |
| `complete: false` instead of "nothing found" when not everything could be searched | 09 §14, ADR 0014 |
| Excerpts of up to 4,500 characters, 12,000 in one search; no `content_type` | 09 §14, ADR 0014 |
| Only a copy without scripts and attachments can be opened | 09 §14, 11 §7.1, ADR 0014 |
| Knowledge page for technicians; the PDF in the viewer of the browser | 10 §6.6, ADR 0014 |
| Part D is built | 12 Phase 10 |

## Revision 2.44 -- Phase 10, assistants with sources

Part E of Phase 10 (ADR 0014, decisions 58 to 67). Migration 0031, the event `sources`, the tool `search_customer_knowledge`, and the rules `technician-4`, `customer-9` and `investigation-2`. No new package, no permission and no real model calls.

| Decision | Where |
|---|---|
| The assistants and the investigation search the approved documents; the Admin Agent does not | 07 §10.6, §12, 09 §15 |
| `complete` in place of `available` in the result of the tools; pages, equipment and `applies` | 09 §15 |
| Sources are marks in the text, which the app takes out and shows as titles and pages | 09 §9, §15, ADR 0014 |
| `sources` of a message and of a finding (in place of `evidence_ids`), with their state today | 09 §15, 03 §4.4, ADR 0014 |
| Customers get simple steps from documents for customers, without a link to them | 05 §6.2, ADR 0014 |
| Below an answer: newer version, withdrawn, or no source named | 10 §6.6, ADR 0014 |
| Tests with documents that give orders | ADR 0014 |
| Part E is built | 12 Phase 10 |

## Revision 2.45 -- Phase 10, evaluation and exit check

Part F of Phase 10 (ADR 0014, decisions 68 to 77), the last part. A second local model for the search, two corrections of the investigation, and the first run of the assistants with documents and a real model. No migration, no new package, no permission. Only made-up text went to the free model.

| Decision | Where |
|---|---|
| A reranker on our own machine decides about the order and about "no answer" | 07 §10.5, ADR 0014 |
| The similarity threshold is 0.69 and counts only without the reranker | 07 §10.4, ADR 0014 |
| Searches from Urdu: the target is met for good searches, and open for those of a model | 07 §22, ADR 0014 |
| Reports show no marks of the sources, and what xKiro does to their texts is repaired | ADR 0014 |
| A chat only for questions about manuals (scope `knowledge`) follows after the app is complete | 04 §7, 09 §8.1, 12 Phase 10 |
| Nothing against repeated searches for now | ADR 0014 |
| Results of the search and of the assistants with documents | ADR 0014 |
| Exit check of Phase 10, and what is open before a server is used | 12 Phase 10 |

## Revision 2.46 -- Phase 11, virus scan for files

Part A of Phase 11 (ADR 0015, decisions 1 to 3 and 20 to 28), and the accepted plan of the phase. Migration 0032, the event `EvidenceCheckRequested`, and the jobs `check_file` and `resume_file_checks`. No new package, setting or permission.

| Decision | Where |
|---|---|
| A PDF of a complaint or job is opened only after a virus scan; photos need none | 11 §9.4, ADR 0015 |
| States `checking` and `refused`, shown in lists; `state` and `refusal` in `FileOut`; `409 FILE_NOT_READY` | 03 §4.10, 09 §12.4, 10 §12 |
| A form does not wait for the scan of its files | 09 §12.4, ADR 0015 |
| A scan that did not work is tried again, up to every 6 hours | 08 §13.3 |
| Older PDFs are scanned too, and are closed until then | ADR 0015 |
| The parts of Phase 11 | 12 Phase 11 |

## Revision 2.47 -- Phase 11, completion report

Part B of Phase 11 (ADR 0015, decisions 4 to 10 and 29 to 39). Migration 0033, the table `completion_reports`, and `GET /complaints/{id}/reports`. No new package, setting or permission.

| Decision | Where |
|---|---|
| Accepting a technician's report saves a report for the customer, with fixed rules and unchanged words | 03 §4.11, 09 §11.4, ADR 0015 |
| The admin sees before what the customer will read, hides lines, and adds observations and files | 09 §11.2, 10 §6.2 |
| The customer reads it when the job is finished, and can print it | 09 §10.2a, 10 §6.5 |
| Customers can open files of a technician that an admin shared | 04 §7, 09 §12.4, 11 §9.4 |
| Older jobs have no report | ADR 0015 |
| Part B is built | 12 Phase 11 |

## Revision 2.48 -- Phase 11, notifications in the app

Part C of Phase 11 (ADR 0015, decisions 11 to 13, 19 and 40 to 50). Migration 0034, the table `notifications`, four endpoints, the permission `notification:read_own`, and the regular job `delete_old_notifications`. No new package, setting or event.

| Decision | Where |
|---|---|
| A notification is written in the transaction of the change, and has a type and IDs but no text | 03 §4.13, 08 §14, ADR 0015 |
| Who hears of what; nobody hears of their own action; admins do not hear of a cancellation | 08 §14, §14.3 |
| The list, the unread number, and marking as read; everybody only their own | 04 §6, §7, 09 §28 |
| The bell and the list; a click opens the page and not the chat | 10 §6, §7.6, 08 §14.1 |
| Deleted after 90 days | 08 §14, 11 §17.2 |
| The summary of Doc 09 is now §29 | 09 |
| Part C is built | 12 Phase 11 |

## Revision 2.49 -- Phase 11, email, retries and reminders

Part D of Phase 11 (ADR 0015, decisions 13 to 19 and 51 to 65). Migration 0035, the table `notification_emails`, `users.emails_enabled`, the event `EmailRequested`, the job `send_email`, the regular jobs `resume_emails` and `send_information_request_reminders`, and three endpoints. The system permission `information_request:remind`. Settings `EMAIL_SENDER`, `EMAIL_FROM`, `EMAIL_ONLY_TO` and `RESEND_API_KEY`. No new package.

| Decision | Where |
|---|---|
| Who gets an email, and what it never says | 08 §14, 11 §6.8, ADR 0015 |
| The email is saved with the change, checked again before sending, and sent at most once by itself | 03 §4.13, 08 §14.4 |
| Off by default; `EMAIL_ONLY_TO`; never to example.com | 08 §14.4, ADR 0015 |
| One reminder of an open question to a customer; for "Is it fixed?" with the day on which the complaint closes | 08 §14.1, §14.3, 09 §28 |
| A switch for emails for every person | 09 §28.1, 10 §6 |
| Admins see failed emails and send them again | 09 §28.2, 10 §6.4 |
| A link opens its page also after signing in | 10 §6 |
| Part D is built | 12 Phase 11 |

## Revision 2.50 -- Phase 11, proof and exit check

Part E of Phase 11 (ADR 0015, decisions 66 to 69), the last part. Only tests and documents: no change of the app, no migration, no new package, setting or permission.

| Decision | Where |
|---|---|
| Emails are proven with real processes: killed workers, a silent or missing provider, and no Redis | 08 §14.4, ADR 0015 |
| One test follows a complaint the whole way, to the report that the customer reads | 12 Phase 11 |
| Exit check of Phase 11, what is not shown, and what is open before a server is used | 12 Phase 11 |

## Revision 2.51 -- Phase 12, plan, scans and secrets

The plan of Phase 12 and its Part A (ADR 0016). A new workflow on GitHub, `scans.yml`. No migration, and no new package or setting.

| Decision | Where |
|---|---|
| Nine parts without a server or money; the licence and everything that costs money wait until development is complete | 12 Phase 12, ADR 0016 |
| No cloud store in this phase; how long data is kept | 03 §15, ADR 0016 |
| Known weak points in packages stop a merge | 11 §19.3 |
| How each secret is replaced; `REDIS_URL` counts as a secret | 11 §8.4 |
| An email whose text has changed since the first attempt may have arrived, and can be sent again | 08 §14.4 |
| The documentation of Resend was compared with the code | ADR 0015, ADR 0016 |

## Revision 2.52 -- Phase 12, safe files

Part B of Phase 12 (ADR 0016, decisions 19 to 31). `MALWARE_SCANNER=clamav` with the settings `CLAMAV_HOST`, `CLAMAV_PORT` and `CLAMAV_MAX_SIGNATURE_DAYS`, a service in `docker-compose.yml`, and a job in CI. New image: `clamav/clamav:1.5.5`. No migration and no new package.

| Decision | Where |
|---|---|
| ClamAV scans files on a server; what counts as "not scanned" | 11 §7.1, §9.4, ADR 0016 |
| Encrypted PDFs do not pass; a document is refused with `password` | 07 §6.2, ADR 0016 |
| Old signatures and wrong settings of the scanner are noticed | ADR 0016 |
| The processes that open a PDF have no network on Linux, and cannot reach into other processes | 11 §7.1, ADR 0016 |
| What Part I must do: no root, and the API in a container of its own | 11 §7.1, 12 Phase 10 |

## Revision 2.53 -- Phase 12, access and audit

Part C of Phase 12 (ADR 0016, decisions 32 to 42). Migration 0036 and the settings `AGENTS_OFF` and `TOOLS_OFF`. In the API contract, `refusal` of a file can be `encrypted`. No new package.

| Decision | Where |
|---|---|
| The database refuses to change audit entries, and to delete them before 36 months | 03 §12, ADR 0016 |
| A workflow run that is given up has an audit entry; a use case without an entry needs a reason | 11 §10.4, ADR 0016 |
| One matrix of who may use which endpoint | 11 §19.1 |
| Every tool names its permission, and search texts are not kept in its record | 04 §9, ADR 0016 |
| Single agents and tools can be switched off without a release | 05, 11 §6.2, ADR 0016 |
| Attacks with a fake model that obeys everything | 11 §19.2 |
| An encrypted PDF of a complaint or job is refused, and says why | 09 §12.4, 11 §9.4, ADR 0016 |
| Doc 04 named a tool that does not exist, and did not mention that a card can approve a request to cancel | 04 §9 |

## Revision 2.54 -- Phase 12, limits and abuse

Part D of Phase 12 (ADR 0016, decisions 43 to 50). New settings: `REQUESTS_PER_MINUTE`, `SEARCHES_PER_MINUTE`, `COMPLAINTS_PER_HOUR`, `NOTES_PER_HOUR` and `CANCELLATIONS_PER_HOUR`. In the API contract, a 429 has `retry_after_seconds` and the header `Retry-After`. No migration and no new package.

| Decision | Where |
|---|---|
| Limits for each person, counted in Redis; without Redis the app goes on without them | 11 §10.6, ADR 0016 |
| They are for each person, and not also for each complaint, as §10.5 said before | 11 §10.5 |
| Every 429 says when to try again | 09 §7 |
| Two messages or files at the same moment cannot go over the older limits | 11 §10.6, ADR 0016 |
| Uploads are refused without a sign-in before the file is read | 11 §10.6, ADR 0016 |

## Revision 2.55 -- Phase 12, logs and state of the background work

Part E of Phase 12 (ADR 0016, decisions 51 to 65). Migration 0037. In the API contract, `GET /health/background` is new, and an `X-Request-ID` of the client is ignored. `LOG_LEVEL` must be `INFO` on a server. No new setting and no new package.

| Decision | Where |
|---|---|
| Only known fields are in the log, and no text of an error or of a library | 11 §16.1, ADR 0016 |
| The server makes every request ID itself; before, the documents let the client send one | 09 §5 |
| Each request, event, task and workflow can be followed | 08 §19, 11 §16.2 |
| Who opened a file, and who was refused, is in the log | 11 §16.1 |
| One problem is a few lines in the log | 11 §16.1 |
| A command and an open health check show the state; 15 alerts with their limits | 08 §19, 11 §16.5, the new guide |
| Signs of life are rows in the database | 03 §4.15, 08 §19 |
| The dispatcher, workers and beat no longer end when the database or Redis is away for long | 08 §6.3, §12 |
| Four events had no receiver and waited forever | 08 §6.3, §14.1 |
| No metrics, dashboards or traces: the documents still asked for them | 11 §16.3, §16.4, §26, 12 |

## Revision 2.56 -- Phase 12, backup and restore

Part F of Phase 12 (ADR 0016, decisions 66 to 85). Migrations 0038 and 0039. New settings: `BACKUP_FOLDER`, `BACKUP_KEY_FILE`, `BACKUP_EVERY_HOURS`, `BACKUP_KEEP_DAYS` and `PG_TOOLS_CONTAINER`. New commands: `backup`, `restore`, `check-files` and `migrate`. In the API contract, the `problem` of an invitation can be `unclear`. `cryptography` is named in `pyproject.toml`; it was installed already.

| Decision | Where |
|---|---|
| A backup every 4 hours and not every 6, because at most 6 hours may be lost | 11 §15.3, ADR 0016 |
| What is in a backup, when it counts, how it is encrypted, and which ones stay | 11 §15.5, ADR 0016 |
| One way back, into an empty place | 11 §15.5, the new guide |
| After a restore, emails and invitations wait until somebody has finished it, and no number of a complaint is given twice | 11 §15.5, ADR 0016 |
| Events of the workflow that got lost with Redis are sent again; before, a complaint could stop for ever without an alert | 06 §14, 08 §15 |
| Rows without files and files without rows are found | 11 §9.4, §15.5 |
| Three new alerts: `backup_old`, `files_missing`, `restore_open` | 11 §16.5, the guide |
| A server changes its database only with `migrate`; rules for new migrations, with a test | 03 §13 |
| Doc 12, Phase 11, still asked for a cloud store before a server is used | 12 |

## Revision 2.57 -- Phase 12, how long data is kept

Part G of Phase 12 (ADR 0016, decisions 86 to 111). Migrations 0040 to 0043. New setting: `CONTENT_RETENTION_MONTHS`. New commands: `retention` and `erase`. In the API contract, complaints have `content_deleted_at`. No new package.

| Decision | Where |
|---|---|
| One list of all data, with how long it is kept; a test finds what is missing | 03 §12, ADR 0016 |
| Everything typed about a complaint goes with its files 24 months after its end, and not only files and chats | 03 §12, ADR 0016 |
| The complaint stays with number, dates and status, so numbers stay right | 03 §12 |
| Agent runs, records of tools and prepared actions stay with their chat, and not 30 days | 03 §12, ADR 0016 |
| No words and names of people in audit entries; before, Doc 03 §12 said so, and the code did not | 03 §4.19, §12, 11 §10.4 |
| Old data is only counted until somebody switches the deletion on; a wrong clock or a much larger number stops it | 08 §15, 11 §17.2 |
| The records of a workflow stay as long as it waits | 03 §6, 06 §8 |
| Files without a row, and files that were only half written, are deleted | 11 §9.4 |
| Deleting a person or a customer on request, also at Clerk, and again after a restore | 11 §15.5, §17.5, the new guide |
| Two new alerts: `deletion_stopped` and `erasure_open` | 11 §16.5, the guide |
| Questions for a lawyer, and smaller photos, are in the list "After development is complete" | 12 |

## Revision 2.58 -- Phase 12, load and failures

Part H of Phase 12 (ADR 0016, decisions 112 to 123). Migration 0044. New setting: `REQUESTS_AT_ONCE`. In the API contract there is `503 VERY_BUSY`. No new package.

| Decision | Where |
|---|---|
| The goal: 200 people, 200,000 complaints, 95 of 100 pages within half a second | 11 §14.4, ADR 0016 |
| A load tool of our own; it runs by hand | 11 §14.4, README |
| A list asks the database once, and a test counts it | 03 §10 |
| One process of the API serves about 100 people; several need a port each and a proxy | 11 §14.4, ADR 0016 |
| 10 requests at the same time, a line for the others, and `VERY_BUSY` after 5 seconds | 09 §7, 10, 11 §14.4 |
| Every waiting has an end, also for a database that stands still | 11 §14.3 |
| Tests with a whole server that breaks, and a bad day in CI | 11 §14.4, ADR 0016 |
| A worker no longer ends itself when Redis is away for a moment | 08 §15 |
| A guide for a slow app | the guide "When something is wrong" |

## Revision 2.59 -- Phase 12, the package for a server

The first half of Part I of Phase 12 (ADR 0016, decisions 124 to 145). Migration 0045. New settings: `PROXY_ADDRESS`, `PROGRAM`, and secrets as files in `/run/secrets`. A server refuses passwords of the database and Redis with fewer than 16 characters. Three new Docker images, no new package. One version of Python everywhere, 3.13.

| Decision | Where |
|---|---|
| One server with Docker Compose and one script; the images are built there and not published | 11 §24, ADR 0016, the new guide |
| Three users of the database; the app can no longer switch off the protection of the audit | 03 §12, §13, ADR 0016 |
| The earlier documents said that the user of the backups needs to read everything and to make a database. That was not enough: no backup would have counted | 03 §13, ADR 0016 |
| Each program gets only its own secrets, as files; before, each needed the key of Clerk on a server | 11 §8.4 |
| nginx in front, with HTTPS, limits for each address and the sizes of requests | 11 §8.2 |
| One build of the web app for all servers, and old pages stay for open tabs | 10 §3, §19 |
| Five new alerts: `disk_full`, `api_silent`, `api_errors`, `api_slow`, `certificate_ends` | 11 §16.5, 03 §4.15, the guide |
| Logs in the journal of Linux, for 30 days | 11 §17.2 |
| The library of the search no longer reports its use to Microsoft; ADR 0014 said that nothing leaves the server | ADR 0016 |
| A worker no longer ends when Redis goes away: a note about it was still in three places | ADR 0016, the guide |

## Revision 2.60 -- Phase 12, releases, the guides, and the end of the phase

The second half of Part I of Phase 12 (ADR 0016, decisions 146 to 158). No migration, no new setting, no new package and no new image. Every new migration has `oldest_app` from now on.

| Decision | Where |
|---|---|
| A version is a tag of Git, and `fieldops release` brings it in six steps, while people work | 11 §24, ADR 0016, the new guide |
| `fieldops back` brings the version before, with the database as it is | 11 §24, ADR 0016, the new guide |
| Each migration says which app works with it. Before, only the rules of Doc 03 §13 said that the old app should | 03 §13, 11 §15.4 |
| Without a way back the script says so before the backup, stops the app, and makes a second backup | 11 §24, 06 §14, 08 §7 |
| Workers are exchanged before whoever sends them work | 08 §7 |
| CI tries a release and the way back with the real version before | 11 §24, ADR 0016 |
| A restore says before it stops anything whether this version of the app can read the backup | ADR 0016, the guide for releases |
| Every runbook of Doc 11 §23 has a place: new are releases, replacing secrets, and a bad day | 11 §22, §23 |
| Replacing the key of the backups is a command; before, somebody had to change its file by hand | 11 §8.4, ADR 0016 |
| CONTRIBUTING said that versions get a tag "once staging deploys start". Now every version for a server has one | CONTRIBUTING |
| Phase 12 is complete: the exit check, the risks to accept, and Doc 11 §26 point by point | 12, 11 §26 |

## Revision 2.61 -- Pages last in a release, later

Only a plan: nothing is built yet.

| Decision | Where |
|---|---|
| In a release the pages will come last, and on the way back first. The owner accepted it, to be built after Phase 13 | 12 (Phase 13), ADR 0016 (decision 159) |

## Revision 2.63 -- Trying the app on Railway

No migration and no new package. `infra/server` is not changed. (ADR 0017 and revision 2.62 are the livelier look, on a branch of its own.)

| Decision | Where |
|---|---|
| Railway is a place to try everything with made-up data: five services, and all programs of the backend in one container | 11 §24, ADR 0018, the new guide |
| `staging` may use the free models of xKiro; before, only development could. `production` still refuses them | ADR 0018, ADR 0010 |

## Revision 2.64 -- The first deployment on Railway

No migration and no new package. `infra/server` is not changed.

| Decision | Where |
|---|---|
| The backend has a Dockerfile of its own for Railway, without the secret for certificates: Railway refuses to build it otherwise. A test compares it with the one of a server | ADR 0018, the guide for Railway |

## Revision 2.65 -- A demo on Railway with less memory

No migration and no new package. Without `RAILWAY_MODE` nothing changes.

| Decision | Where |
|---|---|
| `RAILWAY_MODE=demo` runs three programs in place of seven, without backups and without search in manuals | ADR 0018, the guide for Railway |
