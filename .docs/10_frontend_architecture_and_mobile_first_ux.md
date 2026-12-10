# 10 — Frontend Architecture and Mobile-First UX

**Project:** FieldOps AI  
**Status:** Architecture proposal  
**Version:** 0.1  
**Scope:** Frontend application architecture, mobile-first experience, navigation, UI composition, API integration, chat UX, role-based interfaces, streaming, state management, and frontend quality.

---

## 1. Purpose

FieldOps AI is a chat-first field-service coordination platform. Its frontend must make conversational AI the primary interaction model for customers while supporting practical operational interfaces for admins and technicians.

The UI must not force every action into chat. Conversation is the primary way to explain, investigate, ask questions, and query operations. Structured interfaces remain essential for reviewing lists, filtering, approving, scheduling, recording evidence, and making decisions.

This document defines the frontend architecture and technology choices. It complements Documents 01–09 and does not change backend responsibilities, authorization policy, or complaint lifecycle orchestration.

## 2. Frontend goals

- Mobile-first design for customers and technicians.
- Responsive, efficient admin experience on phone, tablet, and desktop.
- Conversational interfaces with streaming responses and visible tool/action status.
- Role-aware navigation and feature availability.
- Structured operational screens for lists, detail, approval, assignment, and job execution.
- Accessibility, clear error states, low-bandwidth resilience, and predictable behavior.
- Maintainable component architecture and type-safe API integration.
- UI state must never be treated as authoritative business state.

## 3. Recommended technology stack

Use a TypeScript-first React ecosystem, with Expo as the application platform.

| Concern | Recommendation | Rationale |
|---|---|---|
| App framework | Expo + React Native | Shared mobile application; mature tooling and native capabilities |
| Language | TypeScript, strict mode | Safer API contracts and refactoring |
| Navigation | Expo Router | File-based routing, deep links, layouts, nested navigation |
| Styling | NativeWind (Tailwind-style utility classes for React Native) | Tailwind familiarity, consistent tokens, rapid responsive UI development |
| UI primitives | React Native primitives + carefully selected accessible component library | Avoid web-only components; maintain native interaction behavior |
| Forms | React Hook Form + Zod | Validation and reliable form state |
| Server state | TanStack Query | Caching, query invalidation, retries, pagination, mutations |
| Local/UI state | Zustand (only for shared client state) + React state | Lightweight state; do not duplicate server data |
| API client | Typed client generated from OpenAPI where practical; thin fetch wrapper | Keep API contract aligned with backend |
| Chat transport | Fetch streaming/SSE-compatible parser | Handle streaming POST requests and event contracts |
| Authentication | Clerk Expo SDK | Hosted identity, session/token management |
| Secure local storage | Expo SecureStore for sensitive small values; Clerk-managed session where possible | Avoid storing tokens in ordinary AsyncStorage |
| Device capabilities | Expo modules (camera, image picker, location when permitted, notifications) | Native features without custom native code initially |
| Testing | Jest or Vitest-compatible setup as supported; React Native Testing Library; Maestro for E2E | Unit, component, and realistic mobile workflows |
| Observability | Sentry (or equivalent) with privacy filtering | Capture crashes, frontend errors, and performance |
| Build and release | EAS Build, EAS Submit, EAS Update with release-channel discipline | Reproducible mobile builds and controlled delivery |

**Important styling note:** NativeWind offers Tailwind-like syntax in React Native, but it is not identical to browser Tailwind CSS. Its supported utilities and configuration differ. Confirm compatibility with the selected Expo SDK and NativeWind release before locking versions. Do not mix arbitrary web Tailwind plugins into the native app.

### 3.1 Platform decision

Recommended initial delivery: **one Expo React Native application** for Android and iOS, with responsive layouts and role-specific experiences.

**Decision:** this one Expo app serves customers, technicians, and admins. There is no separate web application. Admin users get tablet- and desktop-friendly layouts from the same codebase through responsive design; if larger-screen admin use becomes a major requirement, the Expo Web target is validated for it (component behavior, accessibility, responsive layouts) rather than assumed to translate from mobile-native UI.

## 4. Application architecture

Organize frontend code by feature/domain, with shared infrastructure separated from role-specific screens.

```text
Expo App
│
├── App Shell
│   ├── Authentication / Session
│   ├── Role and Organization Bootstrap
│   ├── Navigation
│   ├── Theme / Design Tokens
│   └── Global Error Boundary
│
├── Features
│   ├── Conversations
│   │   ├── Conversation List
│   │   ├── Chat Screen
│   │   ├── Message Composer
│   │   ├── Streaming Renderer
│   │   └── Tool / Action Status
│   ├── Customer
│   │   ├── New Issue Conversation
│   │   ├── Complaint List
│   │   └── Complaint Detail / Timeline
│   ├── Admin
│   │   ├── Operations Overview
│   │   ├── Approval Queue
│   │   ├── Complaint Management
│   │   ├── Assignment / Scheduling
│   │   ├── Technician Directory
│   │   └── Operational Assistant
│   ├── Technician
│   │   ├── My Jobs
│   │   ├── Schedule
│   │   ├── Work Order Detail
│   │   ├── Job Execution
│   │   ├── Evidence Capture
│   │   └── Technician Assistant
│   └── Knowledge
│       ├── Search
│       └── Knowledge Results
│
├── Shared UI
│   ├── Buttons / Inputs / Cards
│   ├── Status / Priority / Badges
│   ├── Lists / Empty States
│   ├── Modal / Sheet / Dialog
│   ├── Timeline
│   ├── Evidence Viewer
│   └── Accessible Components
│
├── Data / Infrastructure
│   ├── API Client
│   ├── OpenAPI Types
│   ├── TanStack Query
│   ├── Streaming Transport
│   ├── Authentication Adapter
│   ├── Upload Manager
│   └── Offline / Retry Support
│
└── Domain Utilities
    ├── Formatting
    ├── Validation
    ├── Permissions (UI hints only)
    └── State / Status Mapping
```

## 5. Suggested project structure

```text
apps/
  mobile/
    app/
      _layout.tsx
      (auth)/
      (customer)/
      (admin)/
      (technician)/
      conversations/
      complaints/
      work-orders/
      knowledge/
    src/
      features/
        conversations/
        customer/
        admin/
        technician/
        knowledge/
      components/
        ui/
        layout/
        forms/
      lib/
        api/
        auth/
        query/
        streaming/
        uploads/
        telemetry/
      hooks/
      stores/
      domain/
      types/
      constants/
      styles/
packages/ (optional monorepo packages)
  api-types/
  api-client/
  design-tokens/
  shared-utils/
```

Use Expo Router route files as thin composition/navigation boundaries. Business logic belongs in feature modules and service functions, not route components.

A monorepo is optional. Start with a single Expo application if the team is small. Add shared packages only when a second app, web frontend, or genuinely reusable module exists. Premature monorepo infrastructure is another way developers can spend a week avoiding the actual product.

## 6. Role-aware application shell

After authentication, the frontend obtains a backend-verified user profile, organization membership, role, and permitted capabilities. Clerk establishes identity; backend authorization is authoritative.

The app shell must:
1. Retrieve and validate the authenticated session.
2. Call `GET /api/v1/me` (Doc 09 §4.1) for memberships, active organization, roles, and permission hints.
3. Resolve active organization and server-provided role/capabilities.
4. Select the appropriate navigation shell.
5. Handle loading, denied, missing membership, and expired-session states.

Never trust role claims from local UI state alone to authorize backend actions. UI gating is only for usability.

### 6.1 Customer navigation

A compact mobile structure:

- **Home**: start a conversation, recent complaints, important status.
- **Conversations**: list and continue conversations.
- **Complaints**: complaint records and status/timeline, with the actions in §6.5 (confirm, add details, cancel, reopen).
- **Profile**: account and preferences.

Primary action is “Tell us what happened” or “Start a conversation,” not a long complaint form. A short structured fallback form (Doc 09 §10.4) is shown only when chat is unavailable.

### 6.2 Admin navigation

Mobile: bottom navigation or a small role-aware navigation structure.

- **Overview**: operational summary and important queues.
- **Approvals**: pending complaint approvals, decisions, aging.
- **Complaints**: searchable/filterable complaint list.
- **Work**: assignment, scheduling, active work orders.
- **Assistant**: general admin conversations.
- Additional screens accessible through menus if needed: **Setup** (§6.4), technicians, reports, knowledge, settings.

Desktop/tablet (if supported) may use a sidebar and denser tables. Prioritize responsive behavior and information hierarchy.

### 6.3 Technician navigation

- **My Jobs**: actionable assigned work, prioritized by schedule/status.
- **Schedule**: upcoming work and time windows.
- **Assistant**: general technician assistant conversation.
- **Knowledge**: manuals, troubleshooting, parts.
- **Profile**: settings and "My time off" (§6.4).

A technician's job detail should make next action obvious, including start/resume, required checklist, evidence, blockers, parts, and submit completion.

### 6.4 Admin setup screens

Admins reach setup from the menu: **Setup**. Viewing needs `setup:read` and editing needs `setup:manage`. The UI hides actions the person cannot use, but the backend enforces the rules (Doc 09 §26). Routes live under `(admin)/setup/`, and the code under `src/features/admin/setup/`.

**Screens**

1. **Setup home.** A checklist from `GET /admin/setup/status`: counts for skills, regions, asset types, technicians, customers, contacts, and assets, a "Ready for assignments" indicator, and issues with links (for example, "3 technicians have no work hours"). The order follows the CSV load order (Doc 09 §26.6).
2. **Catalogs.** Skills, Regions, and Asset types: lists with add, edit, and deactivate. An asset type's detail shows its skills as chips; tap a chip to cycle required, preferred, or none.
3. **Technicians.** A list with warning badges and invitation status. The detail screen has sections for Profile, Skills (level and expiry), Regions, Work hours (a weekly grid; one or more rows per day), Time off, Login (invitation status with send, resend, and revoke), and Deactivate (a refusal lists the blocking work orders).
4. **Customers.** A list, and a detail screen with account information, Contacts (add a contact, invite), and Assets (list and add).
5. **Assets.** A list with filters (customer, type, region, status) and an edit screen. Retire instead of delete.
6. **Invitations.** A list by status. Multi-select people who have not been invited and send in one action. Resend, revoke, and failure reasons are shown.
7. **Import wizard.**
    1. Choose the type. The screen shows the load order and warns when an earlier type is empty (for example, assets before customers).
    2. Download the template.
    3. Upload the file.
    4. Wait while it is checked (progress from `GET /admin/imports/{id}`).
    5. Preview: counts of new, updated, unchanged, and error rows; the error rows with plain reasons; "Download errors file".
    6. Confirm: "Apply N changes". Valid rows apply even when some rows have errors.
    7. Result: the final counts and links to the records.
   To fix errors, the admin downloads the errors file, corrects it, and uploads it again. Re-uploading a file that was already applied changes nothing.
8. **Technician time off.** In the technician Profile (§6.3): "My time off" lists, adds (dates, kind, note), and cancels. A technician cannot edit skills, regions, or work hours.
9. **Assignment screen additions** (Doc 06 §5.3). The work order's required skills show as chips that an admin can edit until the assignment is approved. Each candidate shows the matched skills, region match, open jobs against the cap, and the next time on shift. When nobody is eligible, the screen shows the reasons, "Edit required skills", and "Needs revision".

**Behavior**

- Single-record forms (add a technician, edit an asset, add time off) work well on a phone. The import wizard and long lists work best on a larger screen, so these screens are the first candidate for the Expo Web validation in §23. On a phone the wizard still works, with a compact preview list.
- Forms use React Hook Form and Zod. Server error codes map to the field or to a plain message ("That code is already used").
- Lists use cursor pagination (infinite query) and allowlisted filters.
- Setup actions need a connection. Nothing is queued offline (§13).
- Setup data is not shown to customers. Customers see only their own assets, through `GET /api/v1/me/assets` (Doc 09 §26.8).

### 6.5 Closing-the-loop screens

Backend: Doc 09 §27. Rules: Doc 03 §4.18.

**Customer: complaint screen.** Actions come from `allowed_actions` in the complaint details (Doc 09 §27.1). The app never works out for itself what is allowed.

- **Is it fixed?** While the complaint is `awaiting_customer_confirmation`, the top of the screen and the chat card show two buttons: **Yes, it's fixed** and **No, still a problem**. "No" opens a short form: a required reason and optional photos. Under the buttons: "If we don't hear from you, we'll close this on {date}" (from `confirmation_due_at`).
- **Add details** (notes and photos) while the complaint is open.
- **Cancel complaint.** Before work starts, a confirm dialog ("Cancel this complaint? We'll tell the technician and our team.") and then the complaint is cancelled. After work starts the button reads **Ask to cancel**, and the dialog says our team will decide. The result message follows the API result (`cancelled` or `cancellation_requested`).
- **Reopen** on a completed complaint, with "You can reopen until {date}" (from `reopen_deadline`). After that date the button changes to **Report it again**, which starts a new linked complaint (`follow_up_of_complaint_id`).
- A cancelled complaint shows the reason and, for a duplicate, a link to the original ("Merged into FO-1042").

**Customer: duplicate prompt.** When the app gets `POSSIBLE_DUPLICATE` (the fallback form) or the agent finds similar complaints (chat), it shows the candidates with a button each: **Add details** or **Reopen** (when allowed), and **It's a different problem**. The last one retries with `confirm_not_duplicate: true` and a new idempotency key (Doc 09 §27.3).

**Chat cards** (§7.6). The "Is it fixed?" card is an information-request card with the two buttons. After it is answered it shows the result and stays readable. Status cards cover: completed (confirmed, or closed automatically with the reopen deadline), reopened, cancelled, and "cancellation requested".

**Admin.**

- **Complaint detail:** a Related panel (follow-ups, duplicates, reopen history); **Cancel complaint** and **Mark as duplicate of…** (pick from the same customer's open or recent complaints); shown only while `allowed_actions` allows them.
- **Reopen review:** the review screen shows the customer's reason and photos, the earlier visits (technician, date, report), and the reopen count. Decisions: Approve, Reject (comment required; the earlier outcome stands), Request changes.
- **Cancellation request:** a pinned card with the customer's reason and the work status. Decisions: Approve (cancels) or Reject (comment required; work continues).

**Technician.** A cancelled job shows a "This job was cancelled" card and a push notification, and leaves "My jobs". Chat history for it stays readable.

## 7. Conversation architecture and UX

Conversations are first-class frontend resources, not merely chat screens embedded inside complaint details.

### 7.1 Conversation types and entry points

Conversation scopes (Doc 09 §8.1 owns the enum):
- `general`: no linked entity (admins and technicians).
- `complaint`: customer intake/support, or admin complaint review.
- `work_order`: technician execution support.
- `knowledge`: troubleshooting and knowledge questions, optionally tied to an asset or work order.

`purpose` (`intake`, `support`, `review`, `assignment_review`, `technician_work`) is an optional UX tag, not a permission.

The backend remains authoritative for the conversation's role, ownership, scope, and linked entities.

A user can create a new conversation from:
- Conversation list / “New chat”
- Admin overview / operational assistant
- Technician assistant
- Complaint detail / “Discuss with assistant”
- Work-order detail / “Ask technician assistant”
- Knowledge screen / “Ask about these results”

Entity-linked entry points should pass an explicit entity reference to the backend. The backend validates access and creates the conversation with the correct scope.

### 7.2 Conversation list

Each item can show:
- Conversation title (generated or user-editable if supported)
- Role or assistant type
- Linked complaint/work-order label, when applicable
- Last activity timestamp
- Short preview of last message
- Unread or pending-action indicator where supported

Allow users to search and rename conversations. Archive and delete are deferred until a retention policy exists (Doc 09 §24). Do not implement local-only deletion that falsely implies server data is deleted.

### 7.3 Chat screen

The chat experience includes:
- Message history with role differentiation.
- Streaming assistant output.
- Composer with multiline input.
- Send, stop generation, retry, and edit/resend behavior if supported.
- Attachments and evidence where allowed by the conversation scope.
- Context indicator for linked complaint/work order.
- Tool activity and action outcomes.
- Suggested prompts grounded in role and current context.
- Clear loading and network-failure states.

Do not show internal chain-of-thought. Tool execution can be surfaced as user-safe status, e.g. “Checking pending approvals,” “Searching service manuals,” or “Submitting completion report.”

### 7.4 Tool/action presentation

Distinguish:
- **Tool started:** action is in progress.
- **Tool result:** backend returned data.
- **Mutation pending confirmation:** driven by the `confirmation_required` SSE event (Doc 09 §9); clearly show the proposed action and confirm/cancel controls.
- **Mutation confirmed:** backend success with relevant record/status.
- **Mutation failed:** show clear failure and retry guidance where safe.

Never optimistically label a business mutation as completed before the backend confirms it. For approval, assignment, completion, or destructive actions, show the affected entity and meaningful details. Confirmation UX should be policy-driven, not universal friction.

### 7.5 Chat streaming

Document 09 defines the event contract. Frontend streaming client should:
- Send the authenticated POST request.
- Parse server-sent event framing (including partial chunks, CRLF/LF, multiple data lines if supported).
- Track event IDs and resume only where backend contract supports replay.
- Render text deltas incrementally.
- Render tool events separately from message text.
- Handle final completion, failure, cancellation, and disconnect.
- Avoid duplicate rendering after reconnect.
- Preserve user message and pending state across app interruptions.
- Stop stream cleanly when user cancels, without assuming workflow cancellation unless the API explicitly defines it.

Streaming implementation should be isolated behind a transport abstraction. React components should consume a typed event stream/state, not parse raw bytes.

### 7.6 Cards, deep links, and resuming conversations

**Cards.** The chat renders backend cards (approval, assignment review,
information request, status update) from server data. Buttons call the same
endpoints as the agent tools; cards show live status and disable their
actions once decided or answered; use the card `version` for optimistic
concurrency. Never trust an assistant message that claims something was
approved or answered; the card state is the truth. An information-request
card also offers a short form as an alternative to answering in chat. The
"Is it fixed?" card (§6.5) is an information-request card
with two buttons; status cards also cover completed, reopened, cancelled,
and "cancellation requested".

**Pinned cards (admins).** When an admin opens a complaint chat, pending
approval and assignment reviews appear as pinned cards at the top.

**Push taps.** Expo Router handles the deep link, the app resolves the
conversation (`POST /api/v1/conversations`, Doc 09 §8.1), and the chat
opens scrolled to the card. If the user is signed out, sign in first and
continue; if they lack access, show a neutral "not available" screen.

**Resuming.**
- Customers reopen the complaint chat from "My complaints" or a
  notification. It is the same conversation where they reported the issue.
  "New issue" starts a new intake conversation.
- Admins open "Chat about this complaint" from the approval queue or
  complaint detail, and can start a separate general chat ("New chat").
- Technicians open "Ask AI about this job" from the job screen or a
  notification.

**Badges and refresh.** The chat list shows badges for open information
requests and pending approvals. Messages refetch on push tap, app
foreground, every ~10 seconds while the screen is open, and on the
`card_posted` stream event (Doc 09 §8.3).

## 8. State management

Use a deliberate separation.

### 8.1 Server state: TanStack Query

Examples:
- Conversation list and details
- Complaint lists/details/timelines
- Approval queues
- Work-order lists/details
- Technician schedules
- Knowledge search results
- User profile and organization context

Server state is fetched from the API, cached, invalidated, and reconciled after mutations.

### 8.2 UI state: local React state

Examples:
- Open modal or sheet
- Selected filters before applying
- Composer draft (with safe persistence policy)
- Current tab
- Expanded section
- Temporary form state

### 8.3 Shared client state: Zustand, sparingly

Only state that genuinely spans screens and isn't server-owned:
- Active organization selection (validated against server)
- UI preferences
- Temporary navigation intent
- Composer/session state if it must persist across route transitions

Do not mirror complaint status, work-order assignment, approvals, or conversation messages in Zustand as a second source of truth.

### 8.4 Cache invalidation

After successful mutations, invalidate the relevant query keys and refetch authoritative state. For streaming tool mutations, invalidate when a confirmed mutation event arrives or when the response returns an authoritative result.

Examples:
- Complaint decision → approval queue, complaint detail, complaint timeline, operational summary.
- Assignment → work-order detail, unassigned complaints, technician schedule.
- Completion submission → work order, technician job list, complaint status/timeline.

## 9. API integration

The API client:
- Attaches Clerk session tokens using the supported token retrieval flow.
- Adds request/correlation IDs where required.
- Uses typed request/response schemas.
- Handles standard errors and validation errors consistently.
- Does not bypass backend business use cases.
- Supports pagination, filtering, idempotency keys, and version preconditions as specified by Document 09.
- Keeps endpoint paths in a centralized API layer, not scattered through components.

Use OpenAPI as the source for generated types and, where beneficial, generated endpoint clients. Generated artifacts should be checked into or generated in a reproducible build step. Keep handwritten code limited to domain-friendly wrappers and transport concerns.

## 10. Forms and structured operations

Chat is not a substitute for every structured task.

Use structured UI for:
- Complaint/approval review with evidence and policy checklist.
- Technician assignment and scheduling.
- Work-order execution checklist.
- Measurements and parts used.
- Evidence capture/upload.
- Completion submission.
- Filters and bulk operations where supported.

Use React Hook Form and Zod for client-side validation, while backend validation remains authoritative.

### 10.1 Human approval UX

Approval detail should include:
- Complaint summary and urgency.
- Asset/location details appropriate to admin.
- Evidence and relevant timeline.
- AI recommendation clearly labeled as recommendation.
- Decision choices defined by policy.
- Request-changes option (maps to the `request_changes` decision, Doc 09 §11.4).
- Confirmation summary before submission when consequential.
- Decision status after server confirmation.

The admin can also perform the same approved action conversationally, but the UI and agent tool must use the same application use case and policy enforcement.

## 11. Technician job execution UX

The job workflow screen should be optimized for field use:
- Large tap targets and one-handed interactions.
- Clear job status and next step.
- Asset identification and safety instructions.
- Checklist and required observations.
- Measurement entry with units and validation.
- Camera/photo evidence capture and upload progress.
- Parts usage and blocker reporting.
- Draft/unsent state where permitted.
- Completion summary before submission.
- Network failure and retry behavior.

Avoid requiring long text entry in the field when structured observations, voice input (platform support), or concise notes are more practical. Voice transcription can be an optional input capability, not an assumed backend feature.

## 12. Evidence and upload handling

Evidence uploads may be images, documents, or other supported types, subject to backend policy.

Frontend upload flow:
1. Validate allowed file types, size, and count using API-defined constraints.
2. Request upload initiation from backend.
3. Upload using the authorized destination/strategy returned by backend.
4. Report progress and retry failures safely.
5. Finalize upload if the API requires it.
6. Refresh evidence list and display server-confirmed metadata.

Use Expo Image Picker or Camera as appropriate. Ask for device permissions only when the user initiates the feature. Provide a clear explanation and graceful fallback if permission is denied.

Do not treat a local URI as persisted evidence. Uploaded evidence is only considered attached after backend confirmation.

## 13. Offline and unreliable connectivity

Initial scope should be **network-resilient**, not promise full offline operation.

Support:
- Query cache for recently viewed data.
- Draft message preservation when sending fails.
- Upload retry queue for safely retryable evidence uploads.
- Clear offline banner/state.
- Disable or warn for actions requiring fresh authoritative data.
- Idempotency keys for retried mutations.
- Reconcile queued uploads and drafts when connectivity returns.

Do not queue approvals, assignment decisions, completion submissions, or other consequential mutations for silent offline execution unless a carefully specified offline policy is implemented. The user must know whether an action is pending, failed, or confirmed.

A future offline-first technician mode would require explicit conflict resolution, local persistence strategy, data security, sync protocol, and scope. It is out of initial scope.

## 14. Accessibility and usability

- Minimum practical touch target around 44–48 logical pixels.
- Screen-reader labels for buttons, icons, status changes, and forms.
- Keyboard navigation where platform supports it.
- Dynamic text sizing and contrast.
- Avoid conveying status solely through color.
- Respect reduced motion settings where applicable.
- Manage focus when opening dialogs and when errors occur.
- Provide loading skeletons or stable placeholders without excessive animation.
- Use consistent date/time formatting and explicit time zones where operationally important.
- Support long strings, localization readiness, and right-to-left layouts if future requirements demand them.

## 15. Design system

Establish a small design system:
- Semantic color tokens (background, surface, primary, danger, warning, success, text, border).
- Typography scale.
- Spacing scale.
- Radius and elevation tokens.
- Status mapping for complaint/work-order lifecycle.
- Reusable components with documented variants.

Do not hardcode arbitrary colors and spacing in every feature. NativeWind utility classes should reference tokens where possible. Component styling must remain consistent across role-specific shells.

## 16. Security and privacy on the frontend

- Clerk session/token handling through supported SDK patterns.
- Never expose secrets or privileged backend credentials in the app bundle.
- Avoid storing sensitive complaint/evidence content in logs, crash reports, or analytics.
- Secure local storage for sensitive small data; use platform-secure capabilities where applicable.
- Clear user-specific cache on logout or organization/identity changes.
- Prevent cross-account leakage when switching users.
- Backend authorization is mandatory for all protected resources and actions.
- UI permission checks are convenience only.
- Use safe rendering for user-supplied content; avoid rendering arbitrary HTML.
- Do not log raw prompts, transcripts, attachments, or tool payloads by default.

## 17. Performance

- Paginate conversation history and large lists.
- Use virtualized lists for messages and operational data.
- Avoid unnecessary rerenders during streaming; batch text updates where practical.
- Optimize image previews and evidence thumbnails.
- Lazy-load feature screens where supported.
- Keep startup work limited to authentication and essential bootstrap.
- Use TanStack Query cache policies appropriate to data freshness.
- Profile on representative low- and mid-range Android devices, not only a developer's high-end phone.

## 18. Testing strategy

### Unit tests
- Domain/status mapping.
- Validation schemas.
- API wrapper behavior.
- SSE event parser.
- Permission/visibility helper functions (UI only).
- Query key and invalidation logic.

### Component tests
- Chat composer.
- Streaming message rendering.
- Tool/action status components.
- Approval decision UI.
- Job checklist and measurement entry.
- Evidence upload state.
- Loading, empty, error, and retry states.

### End-to-end tests (Maestro or equivalent)
- Clerk login and role bootstrap (use test environment).
- Customer starts conversation and creates complaint through AI.
- Admin general conversation queries pending approvals.
- Admin approves a complaint from structured UI.
- Admin assigns technician.
- Technician general assistant lists their work.
- Technician opens work order, records observation/evidence, submits completion.
- Unauthorized role cannot access another role's screen or data.
- Network interruption and retry behavior.

Tests must verify backend-confirmed outcomes, not merely UI text.

## 19. Release and environment management

Use separate development, staging, and production environments:
- Distinct API base URLs and Clerk configurations.
- EAS build profiles and release channels.
- Feature flags for unfinished capabilities.
- No production data in test fixtures.
- Controlled OTA updates: only compatible updates for the currently installed native runtime.
- Rollback strategy for bad releases.
- Store release checklist and environment verification.

## 20. Frontend telemetry

Track:
- App crashes and unhandled errors.
- API latency/error rate (without sensitive payloads).
- Screen-level performance.
- Chat stream connection failures and duration.
- Upload failures.
- Important UX funnel events, with privacy review.

Telemetry must not contain complaint transcripts, names, addresses, access tokens, private evidence, or sensitive tool arguments. Use opaque IDs or redacted metadata only where justified.

## 21. Architecture boundaries

Frontend responsibilities:
- Display data and collect user input.
- Manage navigation, presentation state, and client cache.
- Send authenticated API requests.
- Render chat streams and tool activity.
- Capture and upload evidence.
- Provide usability and client-side validation.

Frontend must not:
- Implement authoritative business rules.
- Directly access PostgreSQL or Redis.
- Execute LangGraph workflow controls.
- Grant or determine real permissions.
- Decide lifecycle transitions.
- Trust LLM-generated claims of completed actions.
- Bypass API contracts for mutations.

## 22. Initial implementation plan

The canonical build order is **Document 12 §10**. Frontend work follows
Doc 12's phases: 4 (foundation and structured screens), 4.5 (setup screens and import), 5 (conversation
and streaming UI), 6 (customer agent), 7 (workflow-driven admin approval
screens), 8 (admin assistant and operational views), 9 (technician
experience), 10 (knowledge), and 11--12 (resilience, accessibility,
telemetry, E2E, release).

Prioritize vertical slices that integrate frontend, API, agent, and business use cases. A screen is not complete merely because it renders mock data.

## 23. Open decisions

Resolve during implementation:
- How the Expo Web target is used (and validated) for admin on desktop-sized screens. The setup import wizard and long setup lists are the first candidates (§6.4).
- NativeWind release compatibility and component library selection.
- Exact offline draft/evidence scope.
- Conversation archive/rename/delete policies.
- Push notification strategy and supported notification actions.
- Attachment type/size constraints and upload mechanism.
- Voice input and speech-to-text requirements.
- Localization and RTL requirements.
- Whether shared API/design packages justify a monorepo.

## 24. Recommended baseline

Start with:

**Expo + React Native + TypeScript + Expo Router + NativeWind + Clerk + TanStack Query + React Hook Form + Zod + Zustand (limited use) + Expo SecureStore + EAS.**

Keep the architecture feature-oriented and API-first. Build a chat-first experience with structured operational screens where they are more effective. The frontend remains a client of backend use cases; the backend owns authorization, business state, and lifecycle orchestration.
