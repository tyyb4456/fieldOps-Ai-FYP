# 10 — Frontend Architecture and Mobile-First UX

**Project:** FieldOps AI  
**Status:** Architecture proposal  
**Version:** 0.2 (frontend stack changed to React + Vite; ADR 0001)  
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

Use a TypeScript-first React ecosystem, delivered as a responsive, mobile-first web application built with Vite (ADR 0001).

| Concern | Recommendation | Rationale |
|---|---|---|
| App framework | React + Vite (single-page application) | Fast dev server and builds; one codebase for phone, tablet, and desktop browsers |
| Language | TypeScript, strict mode | Safer API contracts and refactoring |
| Navigation | React Router (data/library mode) | Nested layouts, route guards, deep links via URLs |
| Styling | Tailwind CSS v4 (`@tailwindcss/vite`) with CSS-variable design tokens | Utility styling, consistent tokens, mobile-first breakpoints |
| UI primitives | shadcn/ui (Radix-based, copied into `src/components/ui/`) + lucide-react icons | Accessible primitives we own and can adapt; dialogs, sheets, drawers, menus, forms |
| Toasts | Sonner (shadcn/ui `sonner` component) | Non-blocking feedback for mutations and failures |
| Forms | React Hook Form + Zod | Validation and reliable form state |
| Server state | TanStack Query | Caching, query invalidation, retries, pagination, mutations |
| Local/UI state | React state, and context for the few shared values | Zustand only when something really needs it; nothing does so far (ADR 0009) |
| API client | Typed client generated from OpenAPI where practical (e.g. `openapi-typescript` + `openapi-fetch`); thin fetch wrapper | Keep API contract aligned with backend |
| Chat transport | Fetch streaming/SSE-compatible parser | Handle streaming POST requests and event contracts |
| Authentication | Clerk React SDK | Hosted identity, session/token management |
| Sensitive local storage | Clerk-managed session only; no tokens in `localStorage` | Reduce token theft through XSS |
| Device capabilities | Browser APIs: `<input type="file" accept="image/*" capture>`, MediaDevices (camera), Geolocation when permitted, Web Push via a service worker | Device features without a native app |
| Installability | Progressive Web App (web manifest + service worker, e.g. `vite-plugin-pwa`), added when push notifications land | Home-screen install for technicians; push on supported browsers |
| Testing | Vitest + React Testing Library (jsdom) + MSW for API mocking; Playwright for E2E with mobile viewports | Unit, component, and realistic browser workflows |
| Lint / format | oxlint + Prettier (with `prettier-plugin-tailwindcss`) | Fast lint, consistent formatting |
| Observability | Sentry (or equivalent) with privacy filtering | Capture frontend errors and performance |
| Build and release | `vite build`, once for all servers. What differs is in `/config.js`, which the server writes. nginx gives the files out (Phase 12, Part I) | What was tested is what is released |

**Important styling note:** shadcn/ui components are source code generated into the repository, not a dependency. Restyle them through the design tokens (§15) rather than by editing colors in each feature. Mobile-first means base classes target phones and `md:`/`lg:` variants add tablet and desktop layouts.

### 3.1 Platform decision

Recommended initial delivery: **one responsive React web application** (React + Vite + TypeScript), usable in mobile browsers for customers and technicians and on desktop for admins.

**Decision (ADR 0001, replaces the earlier Expo decision):** this one web app serves customers, technicians, and admins. There is no separate native app in the MVP. Phones get mobile-first layouts (bottom navigation, sheets, large tap targets); tablets and desktops get sidebar navigation and denser tables from the same codebase. The app can be installed as a PWA. A native app (for example Capacitor wrapping this app, or React Native) is revisited only if a requirement appears that the browser cannot meet, such as reliable background uploads or iOS push beyond what Web Push supports.

## 4. Application architecture

Organize frontend code by feature/domain, with shared infrastructure separated from role-specific screens.

```text
React Web App (Vite)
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
frontend/
  index.html
  vite.config.ts
  components.json          # shadcn/ui configuration
  public/
  src/
    main.tsx
    app/                   # app shell: providers, router, layouts, route guards
      router.tsx
      providers.tsx
      layouts/             # AuthLayout, CustomerLayout, AdminLayout, TechnicianLayout
    routes/                # thin route modules, grouped by role
      auth/
      customer/
      admin/
      technician/
      conversations/
      complaints/
      work-orders/
      knowledge/
    features/
      conversations/
      customer/
      admin/
      technician/
      knowledge/
    components/
      ui/                  # shadcn/ui generated primitives
      layout/
      forms/
    lib/
      api/
      auth/
      query/
      streaming/
      uploads/
      telemetry/
      utils.ts             # cn() helper used by shadcn/ui
    hooks/
    stores/
    domain/
    types/
    constants/
    styles/
    test/                  # Vitest setup, MSW handlers, test utilities
  e2e/                     # Playwright specs
```

Route modules are thin composition/navigation boundaries. Business logic belongs in feature modules and service functions, not route components.

A monorepo is optional. Start with a single application in `frontend/`. Add shared packages only when a second app, web frontend, or genuinely reusable module exists. Premature monorepo infrastructure is another way developers can spend a week avoiding the actual product.

## 6. Role-aware application shell

After authentication, the frontend obtains a backend-verified user profile, organization membership, role, and permitted capabilities. Clerk establishes identity; backend authorization is authoritative.

The app shell must:
1. Retrieve and validate the authenticated session.
2. Call `GET /api/v1/me` (Doc 09 §4.1) for memberships, active organization, roles, and permission hints.
3. Resolve active organization and server-provided role/capabilities.
4. Select the appropriate navigation shell.
5. Handle loading, denied, missing membership, and expired-session states.

Never trust role claims from local UI state alone to authorize backend actions. UI gating is only for usability.

**How it is built (Phase 4, ADR 0007)**

- Each role has an area: `/customer`, `/admin`, `/technician`. `/` opens the area used last in this tab, or the first of admin, technician, customer. Someone who opens the area of a role they do not have sees a page that says so.
- A person with several roles switches with a control in the header and works in one area at a time. A person without a role, or without access to an organization, sees what to do next.
- A person with several organizations chooses one first, and switches on the profile page. The choice (only the ID) is kept in `sessionStorage` for the tab, belongs to one person, and is deleted on sign-out.
- The data cache belongs to one person in one organization. A change of either starts with an empty one.
- Phones have the navigation at the bottom, and screens from 768px a sidebar.
- **The bell** (Phase 11, ADR 0015) is in the bar on top of a phone, and a row in the sidebar. It has the number of unread notifications of all roles of the person, at most "99+". It asks every half minute. It opens `/{area}/notifications`, which is the same list in every area. A click on a notification marks it as read and opens the review, the job, or the complaint. A person with several roles also sees for which role it is. If the job is not theirs any more, the click only marks it. "Mark all as read" goes up to the newest one on the screen.
- All words of the notifications are in one file, `features/notifications/words.ts`, so that they can be translated later. A reminder of "Is it fixed?" also says on which day the complaint closes.
- **The switch "Send me emails"** is on the profile page of every role. It says that the list in the app always has everything.
- **A link in an email** opens its page also for somebody who has to sign in first. After signing out, the next person starts on their own home.
- Until their phases, there are no entries for schedule, nor for knowledge except for admins. The chat has one while somebody answers in this area (`chat_areas` in `/me`): "Conversations" for customers, "Assistant" for admins and technicians.
- Every screen that loads something uses `QueryState`, which has the loading, empty, error, and "may be out of date" states.

**Forms, dialogs, and changes (Phase 4)**

- A form is a Zod schema, `useActionForm`, and one `useAction`. Fields come from `components/forms/`. Problems that the API names in `details.fields` are shown beside their fields, and the first one gets the focus. Other errors are shown above the buttons.
- Which dialog is open does not depend on `allowed_actions`. After a conflict the new state is loaded, and the dialog stays open with the typed text. If the action is not possible any more, the dialog says so and cannot be sent, but the text can still be copied.
- A tap beside a dialog does not close it, so no text is lost by accident.
- A toast only says that something worked, or that a button without a form failed. Toasts disappear when the person signs out.
- Dates are shown in the time zone of the device.

### 6.1 Customer navigation

A compact mobile structure:

- **Home**: start a conversation, recent complaints, important status.
- **Conversations**: list and continue conversations.
- **Complaints**: complaint records and status/timeline, with the actions in §6.5 (confirm, add details, cancel, reopen).
- **Profile**: account and preferences.

The primary action is “Report a problem”, which opens a short form (Doc 09 §10.4). It always stays. While the assistant answers, a problem can also be reported in the chat: with “Report a problem in the chat” on the Conversations page, and with the small link “Tell the assistant instead” above the form, which takes the chosen equipment and the typed text along. The chat becomes the first choice only after the evaluation of Phase 6 (ADR 0010, decision 9).

### 6.2 Admin navigation

Phone: bottom navigation or a small role-aware navigation structure.

- **Overview**: operational summary and important queues.
- **Approvals**: pending complaint approvals, decisions, aging.
- **Complaints**: searchable/filterable complaint list.
- **Work**: assignment, scheduling, active work orders.
- **Assistant**: general admin conversations.
- Additional screens accessible through menus if needed: **Setup** (§6.4), technicians, reports, knowledge, settings.

Desktop/tablet uses a sidebar (shadcn/ui `Sidebar`) and denser tables. Prioritize responsive behavior and information hierarchy.

**On a phone**, the profile of an admin is in the bar on top, because five entries are the most that fit at the bottom (Phase 5). So is Knowledge (Phase 10). When a person with several roles has no room for the switch there, it goes into a second line.

**What Phase 4 has.** Overview, Reviews (the "Approvals" above, with all four kinds of decision), Complaints, and Profile. Phase 4.5 adds Setup (§6.4). Work orders are part of the complaint screen, so there is no "Work" entry yet.

- **Overview**: how many decisions of each kind wait, the next five, and the complaints by status. Each number opens its list, except the open safety risks, because the list has no severity filter.
- **Lists** are tables on a large screen and cards on a phone. Their filters are kept in the address, so "back" and a copied link show the same list.
- **Review**: what the decision needs to know, and the buttons from `allowed_actions`. After a decision, the screen says what happens next.
- **The next step runs in the background.** While the workflow has work to do, the complaint and a decided review ask for the new state every three seconds. They stop as soon as somebody has to act.
- **Choosing a technician**: every candidate with skills, region, and open jobs against the cap, and everybody who cannot do it with all reasons in plain words. Required skills are shown, and can be edited until somebody has the job (§6.4). When nobody is eligible, the screen says so and can check again. An admin can also take a job away from a technician who has too many.
- **What the customer will see** (Phase 11, ADR 0015): below the technician's report, each line of the work and the parts is selected, and observations, photos and files are not. The admin selects, and cannot rewrite. The last line of the work stays. The dialog that accepts the report counts once more what the customer will read. Later the complaint shows "What the customer sees of the work".
- **A report that says "not fixed"** cannot be accepted. The admin sends it back or gives the job to somebody else.

### 6.3 Technician navigation

- **My Jobs**: actionable assigned work, prioritized by schedule/status.
- **Schedule**: upcoming work and time windows.
- **Assistant**: general technician assistant conversation.
- **Knowledge**: manuals, troubleshooting, parts.
- **Profile**: settings and "My time off" (§6.4).

A technician's job detail should make next action obvious, including start/resume, required checklist, evidence, blockers, parts, and submit completion.

**From Phase 9 (ADR 0013).** A job has "Add a part" beside "Add an update", and "I cannot go on" with a reason and a text. While a blocker is open, the page shows it with the button "I can go on", and the card in the list of jobs says "Cannot go on". The other buttons stay. An admin sees the blocker, and the earlier ones, on the work order.

**What Phase 4 has.** My jobs and Profile. Schedule, assistant, and knowledge follow with their phases, and photos in Phase 4.5. "My time off" is in the Profile (§6.4).

- **My jobs**: "Needs your attention" with new jobs and the questions to this technician, and below it the open or finished jobs. Both refresh by themselves every half minute.
- **A job** has one clear next step at the top: start, finish and report, change a report that came back, or add what is missing. Below it: the instructions, the problem with the place and the equipment, what was done so far, also by an earlier technician, and the reports.
- **The report** is one form. It asks for everything that a complete report needs, so most reports are complete the first time. A report that came back opens with the earlier content, and sending it again also closes the question. A report that is still incomplete, for example from the later chat, leads to a question for only what is missing.
- **A measurement** is sent as it was typed, so no digit is lost.
- **When the job is taken away or cancelled**, the backend no longer shows it to the technician. The page says so. An open form stays with its text, but cannot be sent. A notification says it too (Phase 11).

**What Part A of Phase 9 adds (ADR 0013).** The assistant answers technicians, in the general conversation and from "Ask about this job". A job shows the investigation from before the visit when it has findings, marked as advice that can be wrong. There is no schedule screen: no job has a planned time yet.

### 6.4 Admin setup screens

Admins reach setup from the menu: **Setup**. Viewing needs `setup:read` and editing needs `setup:manage`. The UI hides actions the person cannot use, but the backend enforces the rules (Doc 09 §26). Routes live under `/admin/setup/` (`src/routes/admin/setup/`), and the code under `src/features/admin/setup/`.

**Screens**

1. **Setup home.** A checklist from `GET /admin/setup/status`: counts for skills, regions, asset types, technicians, customers, contacts, and assets, a "Ready for assignments" indicator, and issues with links (for example, "3 technicians have no work hours"). The status names the screen, and the app opens it with the matching filter (Doc 09 §26.3, §26.4). The order follows the CSV load order (Doc 09 §26.6).
2. **Catalogs.** Skills, Regions, and Asset types: lists with add, edit, and deactivate. An asset type's detail shows its skills as chips; tap a chip to cycle required, preferred, or none.
3. **Technicians.** A list with warning badges and invitation status. The detail screen has sections for Profile, Skills (level and expiry), Regions, Work hours (a weekly grid; one or more rows per day), Time off, Login (invitation status with send, resend, and revoke), and Deactivate (a refusal lists the blocking work orders).
4. **Customers.** A list, and a detail screen with account information, Contacts (add a contact, invite), and Assets (list and add).
5. **Assets.** A list with filters (customer, type, region, status) and an edit screen. Retire instead of delete.
6. **Invitations.** A list by status. Multi-select people who can be invited and send in one action. Resend, revoke ("Withdraw"), and failure reasons are shown.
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

- Single-record forms (add a technician, edit an asset, add time off) work well on a phone. The import wizard and long lists work best on a larger screen, so they get a desktop table layout first and are checked at tablet and desktop widths (§23). On a phone the wizard still works, with a compact preview list.
- Forms use React Hook Form and Zod. Server error codes map to the field or to a plain message ("That code is already used").
- Lists use cursor pagination (infinite query) and allowlisted filters.
- Setup actions need a connection. Nothing is queued offline (§13).
- **Nobody overwrites what they did not see.** A form remembers the version it was opened with, although the page behind it loads again by itself. After a `STALE_VERSION`, the form stays open with what was typed, shows "Saved now" with what somebody else changed, and can be sent again. A form sends only the fields that were changed.
- Setup data is not shown to customers. Customers see only their own assets, through `GET /api/v1/me/assets` (Doc 09 §26.8).

**What Part B of Phase 4.5 has (ADR 0008).** The setup home, the catalogs, technicians, customers, equipment, "My time off", and editing the required skills of a job.

**What Part C has.** The Invitations screen, and the same buttons in the section "Sign-in" of a technician and beside each contact person.

- The list shows who has not signed in yet, unless another filter is chosen. The issues of the setup home open it with the filter that shows the people they count.
- The buttons come from `allowed_actions`. Where the backend allows both inviting and resending, there is only "Send again". Every step asks first, because an email cannot be taken back.
- People can be selected while the backend allows inviting them, up to 200 at once. The answer names those who got no invitation, and why.
- While an email is on its way, the screen looks again every three seconds. A failed invitation shows the reason in plain words.

**Failed emails** (Phase 11, ADR 0015). `/admin/setup/emails` lists emails about notifications that could not be sent: for whom, what kind of news, about which complaint, and the problem in plain words. "Send again" asks first, and warns when the first one may have arrived. The setup home has a card for it, and a line under "Worth a look" when there are any.

**What Part E has.** Two pages: `/admin/setup/import` (choose the type, template, upload, earlier imports) and `/admin/setup/import/:id` (check, preview, result). So a reload or another device continues where the admin was.

- While a worker checks or applies the file, the page shows how far it is and looks again every three seconds. The admin can leave it.
- Amber is only for a checked file with something to apply. The rows with errors are shown first.
- A file that was changed on the disk after it was chosen cannot be read by the browser any more. The page says so and asks to choose it again.
- `useAction` tells files apart, so another file never goes out with the old idempotency key.
- Templates and error files are loaded with the sign-in and then saved, because a plain link cannot carry it.
- The admin guide is `guides/set-up-your-organization.md`.

- **Words.** The screens say "equipment" and "equipment type" for asset and asset type, "good to have" for a preferred skill, and "switch off" and "switch on" for inactive and active.
- **Lists** show what is in use first. What is switched off or retired appears with the filter "Show". So a link from the setup home shows exactly the records that the issue counts.
- **Two issues have no filter:** technicians without a job limit, and equipment types without a required skill. Their links open the whole list, where each row shows it.
- **Catalog entries** are changed in the list itself. An asset type has a dialog for its skills: one button for each skill, which goes from not needed to required, to good to have, and back.
- **Work hours:** a night shift is one line, "22:00 – 06:00 (next day)". The API stores it as two rows (Doc 09 §26.3), and the app converts it both ways.
- **Time off and work hours are on the technician's own clock,** for the technician and for the admin, and the screen names the time zone. Time off is whole days or some hours.
- **Switching off a technician with open jobs** is not offered. The screen names the jobs instead.
- **A warning of the backend** (the same serial number twice, kept details of a person) stays on the screen until the person closes it.
- **The setup screens are loaded only when somebody opens them,** so the daily screens do not get slower.

### 6.5 Closing-the-loop screens

Backend: Doc 09 §27. Rules: Doc 03 §4.18.

**Customer: complaint screen.** Actions come from `allowed_actions` in the complaint details (Doc 09 §27.1). The app never works out for itself what is allowed.

- **Is it fixed?** While the complaint is `awaiting_customer_confirmation`, the top of the screen and the chat card show two buttons: **Yes, it's fixed** and **No, still a problem**. "No" opens a short form: a required reason and optional photos. Under the buttons: "If we don't hear from you, we'll close this on {date}" (from `confirmation_due_at`).
- **What we did** (Phase 11, ADR 0015): from the moment the customer is asked, the result, the date, the work, the parts, and what the admin added, with the shared photos and files. After a second visit there are two, the newest first. "Open to print or save" opens a page for one report, without the navigation on paper; the browser prints it or saves it as a PDF.
- **Add details** (notes and photos) while the complaint is open.
- **Cancel complaint.** Before work starts, a confirm dialog ("Cancel this complaint? We'll tell the technician and our team.") and then the complaint is cancelled. After work starts the button reads **Ask to cancel**, and the dialog says our team will decide. The result message follows the API result (`cancelled` or `cancellation_requested`).
- **An old complaint** whose words and files were deleted (`content_deleted_at`, Doc 03 §12) says so in "The problem", with the date, and in lists. Its status, equipment, dates and report stay. A person whose data was deleted on request is "Deleted person 3f2a91" everywhere.
- **Reopen** on a completed complaint, with "You can reopen until {date}" (from `reopen_deadline`). After that date the button changes to **Report it again**, which starts a new linked complaint (`follow_up_of_complaint_id`).
- A cancelled complaint shows the reason and, for a duplicate, a link to the original ("Merged into FO-1042").

**How the customer screens are built (Phase 4).** "Needs your attention" on Home lists the open questions and opens the complaint, where they are answered. Photos came in Phase 4.5, and chat cards in Phase 5 (§7.6). The screens show staff only as "Our team", and never the priority, also to a person who is an admin too.

**Customer: duplicate prompt.** The form asks `GET /complaints/similar` as soon as the equipment is chosen, so the person sees candidates before writing. The backend checks again when it is sent. When the app gets `POSSIBLE_DUPLICATE` (the fallback form) or the agent finds similar complaints (chat), it shows the candidates with a button each: **Add details**, **Reopen**, or **Follow up** (what `allowed_actions` has), and **No, it's a different problem**. Typed text is taken along into the note or the reason. The last one retries with `confirm_not_duplicate: true` and a new idempotency key (Doc 09 §27.3).

**Chat cards** (§7.6). The "Is it fixed?" card is an information-request card with the two buttons. After it is answered it shows the result and stays readable. Status cards cover: completed (confirmed, or closed automatically with the reopen deadline), reopened, cancelled, and "cancellation requested".

**Admin.**

- **Complaint detail:** a Related panel (follow-ups, duplicates, reopen history); **Cancel complaint** and **Mark as duplicate of…** (pick from the same customer's open or recent complaints); shown only while `allowed_actions` allows them.
- **Reopen review:** the review screen shows the customer's reason and photos, the earlier visits (technician, date, report), and the reopen count. Decisions: Approve, Reject (comment required; the earlier outcome stands), Request changes.
- **Cancellation request:** a pinned card with the customer's reason and the work status. Decisions: Approve (cancels) or Reject (comment required; work continues). It cannot be decided while a report is under review. In that case the screen links to the report.
- **Who reads a text:** each field says whether the customer, the technician, or only the team can read it.
- **Open questions** are shown on the complaint, and an admin can withdraw one when `allowed_actions` has `cancel_question`.

**Technician.** A cancelled job shows a "This job was cancelled" card and a notification (Web Push where supported, otherwise in-app), and leaves "My jobs". Chat history for it stays readable.

### 6.6 Knowledge screens for admins (Phase 10, Parts B and C)

- **List** (`/admin/knowledge`): title, kind, equipment, audience, and the state of the newest version, with a search and three filters.
- **Add a document** and **Upload a new version** are pages and not dialogs, because a phone has little room. The form names everything that is missing before it sends, shows how much has been sent, and leads to the document that has the same file. "Technicians and admins" is chosen unless the admin says otherwise.
- **One document**: every version with its state and the reason in plain words, and what helps. The page looks again by itself every three seconds while a file is being checked. "Check again" is there only after a check that did not work.
- **Progress.** While a document is prepared, a bar shows the step and how many pages or pieces of text are done. The page can be left.
- **Look at the text** (Part C). One page at a time, exactly as the assistants will read it, as plain text and never as part of our page. Links lead to the pages that could not be read, have no text, or have signs that nobody can search. "Show the original" puts the PDF beside it, at the same page. It is loaded only then, because it can have 50 MB.
- **Publish** asks once, names the version that it takes the place of, and repeats the warnings. With warnings the button says "Publish anyway".
- **Revoke** needs a reason, which other admins see beside the version. After that, "Delete the file" appears.
- **Edit the details** is a page with the same fields as "Add a document", without the file and the revision. It sends only what was changed. If somebody else was faster, it shows what is saved now and keeps what was typed.
- "Ready to publish" and "Not prepared" are amber, because they wait for the admin. In the list, an earlier version that is published is named below the state of the newest one.
- **Search in the documents** (`/admin/knowledge/search`, Part D) shows what technicians find.

**Technicians** (Part D) have "Knowledge" in their navigation (`/technician/knowledge`): one field, the results with title, version, page, equipment and text, and "Open the document". What was asked is kept for "back", but is in no address. "Nothing was found" is shown only when everything could be searched.

**The PDF** is loaded with the sign-in and shown in the viewer of the browser, at the right page. The app sets the type `application/pdf` itself, so the browser never shows it as a page of the app. On a phone, or without a viewer, "Open in a new tab" opens it, and the page number stands below.

**Sources** (Part E) stand below an answer and below each finding of an investigation: title, version and pages. For technicians and admins they are links to the original at this page. A replaced one says "There is a newer version" and links to it; a withdrawn one is struck through with "Withdrawn, do not use." and has no link. Customers read the same without links. If documents were found and the answer names none, "This answer names no source." stands there.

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

Allow users to search and rename conversations. Chats go by their age (Doc 03 §12). Nobody can archive or delete one by hand. Do not implement local-only deletion that falsely implies server data is deleted.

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
- **Mutation pending confirmation:** a card of the type `confirmation` (Doc 09 §8.5); clearly show the proposed action and confirm/cancel controls.
- **Mutation confirmed:** backend success with relevant record/status.
- **Mutation failed:** show clear failure and retry guidance where safe.
- **Very busy** (`503 VERY_BUSY`): the app tries twice more by itself, after the time that the server says. It is not the same for everybody, so they do not all come back together. A change is sent with the same `Idempotency-Key`. After that it says "Many people are using the app right now".

Never optimistically label a business mutation as completed before the backend confirms it. For approval, assignment, completion, or destructive actions, show the affected entity and meaningful details. Confirmation UX should be policy-driven, not universal friction.

### 7.5 Chat streaming

Document 09 defines the event contract. Frontend streaming client should:
- Send the authenticated POST request.
- Parse server-sent event framing (including partial chunks, CRLF/LF, multiple data lines if supported).
- Track event IDs and continue after a broken connection with `Last-Event-ID` (Doc 09 §8.4).
- Render text deltas incrementally.
- Render tool events separately from message text.
- Handle final completion, failure, cancellation, and disconnect.
- Avoid duplicate rendering after reconnect.
- Preserve user message and pending state across app interruptions.
- Stop stream cleanly when user cancels, without assuming workflow cancellation unless the API explicitly defines it.

Streaming implementation should be isolated behind a transport abstraction. React components should consume a typed event stream/state, not parse raw bytes.

**How it is built (Phase 5, ADR 0009)**

- `src/lib/streaming/sse.ts` reads the framing. `features/conversations/answer-stream.ts` is the transport: it gives typed events, each one once and in order, and repairs a broken connection by itself. It asks for the rest after 0.5, 1, 2, 4, and 8 seconds. 40 seconds of silence also count as broken, because the server gives a sign of life every 15 seconds.
- `features/conversations/chats.ts` keeps what is only in memory: the text that is not sent yet, and the answer that is being written. It belongs to one person in one organization, and stays while they look at other pages. Messages are not kept there. When the answer has ended, the messages from the server replace it, under the same key, so nothing jumps.
- The text stays in the field until `message_started` arrives. If sending fails, it is still there. Sending the same text again uses the same `Idempotency-Key` as long as nobody knows whether it arrived.
- After five tries the screen says that the connection was lost, and that the answer is not. It tries again when the server can be reached, and with a button.
- While a chat is open, the app looks every 10 seconds for what another tab or device has done. It loads only the newer messages.

**The screens**

- Addresses are the same in each area: `/{area}/conversations` and `/{area}/conversations/{id}`. While the chat is off, they do not exist, and no link leads there.
- On a phone and a tablet, the list and the chat are two pages. From 1024px they are beside each other. An open chat fills the screen, and on a phone the navigation at the bottom is hidden.
- The chat is opened with a button on a complaint ("Chat about this complaint") and on a job ("Ask about this job"). Admins and technicians also have "New chat". Customers have "Report a problem in the chat" instead (Phase 6). An empty chat of this kind says what we need to know, and has a link to the form, for example for photos.
- While an answer comes, the person can write on, but not send. Enter sends where there is a mouse or trackpad, and makes a new line on a phone.
- A chat that can only be read says so. Text that was not sent is shown so that it can be copied.
- When the assistant does not work (`ASSISTANT_UNAVAILABLE`), the chat says so and that the message is saved. Beside "Try again", a customer gets a link to the form, or to the complaint that the chat is about.
- A screen reader hears the finished answer once. The messages themselves are not a live region.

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

**How cards are built (Phase 5)**

- `features/conversations/cards.tsx` shows the two saved kinds, and `pinned.tsx` what waits for an admin. A pinned card is only a link to the page of the review. **Nothing is decided in the chat before Phase 8.**
- A question is answered with the same dialog as on the complaint or the job. "Is it fixed?" has its two buttons. A report that came back is changed on the page of the job, where the whole report is, so the card has a link to it.
- Amber is only a question that the person can answer now, and what waits for an admin. A status card is never amber.
- Only the newest status card says what the status is now. The others say what happened.
- While a card is open, the app loads the messages again every 10 seconds, because an answer of a colleague is no new message. What came in the meantime is never lost by that.
- `card_posted` brings a card at once while an answer is being written. Otherwise the app finds it with its next look at the conversation.
- After a conflict the dialog stays open with the typed text, and says that it is not possible any more. It also stays open when a tablet is turned.
- A screen reader hears a new card once, with its text ("New cards in this chat"), and a new decision that waits.
- A technician who lost the job sees that there was a question, but not what was asked.
- What the assistant has prepared is a third kind of card (Phase 6, `confirmation.tsx`). It shows what a click does now, and word for word what will be saved. It is amber only while it has buttons. The button has the name of what it does ("Yes, cancel it", "Ask to cancel"), and the other one is never "Cancel". The assistant names the same buttons, and a test compares them.
- The card says "You confirmed this" only with the answer of the server. If the complaint has changed, it says that nothing was done, and shows the new state and the new button. After a click, the focus goes to the chat. When the connection broke, pressing again uses the same `Idempotency-Key`.
- The card of a new problem shows the equipment and every word that will be sent. It also shows similar complaints ("Is it one of these?"), and then the button is "It’s a different problem, send it". Somebody with several customer accounts chooses one on the card, if the equipment does not say which. A card with "Safety risk" says first to move to safety and to call the emergency number. After the click it shows the reference and the status of the complaint, and where photos can be added. Nothing can be edited on the card: the customer writes what is wrong, and gets a new one.
- A technician's cards (Phase 9, `job-action.tsx`) show the whole report, the blocker or the answer, and link the job. Below "Is the problem fixed?" is the sentence that the technician wrote. "Add photos and files" opens the dialog of the job page; the card is done when it closes with at least one file. A card that ended says why: our team knows it already, the report was sent on the page, or something was written down since.
- Not built yet: badges in the list of chats, and opening a chat at a certain card (ADR 0015, decision 17).

**Notification taps.** In the app, a click opens the page of the complaint, job or review, which has a button to the
chat (ADR 0015, decision 46). For push messages, which are not built, the plan is: the notification opens a URL; React Router handles the deep link, the app resolves the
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
requests and pending approvals. Messages refetch on notification tap, tab
focus/visibility change, every ~10 seconds while the screen is open, and on the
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

### 8.3 Shared client state, sparingly

No package is used for it so far. Drafts and running answers of the chat are in a small class that React reads with `useSyncExternalStore` (§7.5). Zustand is added only when React state and context are not enough (ADR 0009). Only state that genuinely spans screens and isn't server-owned:
- Active organization selection (validated against server)
- UI preferences
- Temporary navigation intent
- Composer/session state if it must persist across route transitions

Do not mirror complaint status, work-order assignment, approvals, or conversation messages there as a second source of truth.

### 8.4 Cache invalidation

After successful mutations, and after a conflict, refetch authoritative state. `useAction` marks all cached data as old. Only what is on the screen is loaded again at once, so this is simple and cannot miss a list. For streaming tool mutations, invalidate when a confirmed mutation event arrives or when the response returns an authoritative result.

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

How it is built (ADR 0007): `openapi.json` and the generated `schema.ts` are committed, and CI fails when one is out of date. `openapi-fetch` uses these types, so a wrong path, field, or a missing `Idempotency-Key` does not compile.

Every change goes through `useAction` (`src/lib/query/use-action.ts`). The only exceptions are sending a message and trying an answer again, because a stream answers them (§7.5). They follow the same rules for the key.

- The key belongs to one action with one input. While no answer has come (no connection, `5xx`, `OPERATION_IN_PROGRESS`), sending the same input again uses the same key. After an answer, or with other input, a new key is used.
- It tries a temporary problem again twice by itself. It never repeats a refusal.
- After a `409` or `404` the latest state is loaded and the message says so. What the person typed stays in the form.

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

The report form starts with what is there already: the last report, and what was written down since (`report_start`, Doc 09 §12.2). It says so, and the technician reads and changes it before sending. "Is the problem fixed?" is never filled in from an update.

The assistant can prepare the same steps in the chat: "I cannot go on", photos and files, the answer to a question, and the report (§7.6). The technician sends each with the button of its card.

## 12. Photos and files

The screens say "photos and files", never "evidence". The contract is Doc 09 §12.4. The code is in
`src/features/files`.

**Choosing.** `FilePicker` has two buttons: "Take a photo" (`accept` the three photo types and
`capture="environment"`, so a phone opens its camera; a computer shows its file chooser) and
"Choose files" (photos and PDF, several at once). The browser asks for the camera only when the
person presses the button. Each file is checked at once against the same limits as the backend
(type, 10 MB, 20 files): one that cannot be sent is shown with the reason and is never sent. The
backend decides in the end, and its refusal is shown beside the file.

**Sending.** One file per request, one after the other, so a weak connection carries one at a
time. The request goes through `XMLHttpRequest`, because `fetch` cannot report how much has gone;
the API client still adds the sign-in and the organization. Each file shows a small picture made
on the device, its state ("Waits to be sent", "Sending…" with a progress bar, "Sent", "Not sent"
with the reason), and the buttons "Try again" and "Remove". A file keeps its Idempotency-Key until
it gets an answer, also while other files are sent (`useAction` keeps a key per input), so a retry
never saves it twice. Nothing is lost when a file fails: the rest goes on.

**A new complaint.** The report is saved first, then its photos, with `draft=false` to the new
complaint. So a bad connection never loses the text, and the report is never sent twice. While
the photos go, the screen says that the report was sent. When all are sent it opens the complaint;
when one failed, the person can try it again, remove it, or go on without it.

**Forms.** Notes, answers, "still a problem", reopening, and the technician's report send their
files first as drafts (`draft=true`) and then name them in `evidence_ids`. The send button waits
while a file is on its way, and while a failed one is neither sent nor removed. After a refusal or
a conflict the dialog stays open with the text and the files, which are still drafts and go with
the next try.

**Adding to a complaint or job.** "Add photos and files" appears only when `allowed_actions` has
`add_files` (the customer's open complaint, the technician's job while the work is under way). Each
file is part of the complaint as soon as it is sent.

**Showing.** "Photos and files" on the complaint (customer, admin, review) and on the job lists what
the backend allows this person to see. A photo is shown from its server-made preview, loaded with
the sign-in, because an `<img>` cannot carry it; its address is freed when the picture goes. The alt
text is "Photo" with the name and the description. A PDF is never shown in our pages: "Save"
downloads it with a name that has the ending of its real type. A PDF that waits for its virus scan
or was refused has a sentence instead of the button, and the list looks again by itself: every 5
seconds in the first two minutes, then every minute (Phase 11, Part A). Staff see who sent each file; a
customer sees only their own side, so it says nothing about who. A saved file's content is never
loaded again after a change, because it does not change.

A local picture of a chosen file is not a saved file. A file counts as attached only after the
backend has answered.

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

The main color is a deep petrol, used for navigation and main actions. Amber (`attention`) is only for what waits for the person, so that it keeps its meaning. Buttons are at least 44px high on a phone.

The look follows ADR 0017:
- Each role has a color (`area`): customers aqua, technicians orange, admins blue. It marks the current page, and the background has a light tint of it. `data-area` on the shell chooses it.
- `glass` is only for the navigation of a phone and what a person presses or slides, never behind text to read.
- Headings use Gabarito (`font-heading`), everything else Geist.
- `EquipmentPicture` draws the equipment by words in the name of its type. The name always stands beside it.
- `ProgressPipe` shows how far a repair is. A new status needs a place in `features/complaints/progress.ts`. The status always stands beside it in words. `Journey` puts both on top of a complaint, job or review.
- `Hero` has the strong color of the role (`strong`), for the most important thing of a page: at most one on a page. Buttons on it are `light` and `light-outline`.
- `Slide` is only for an action that a touch in a pocket must not do. It is a button for the keyboard, a mouse and a screen reader, and two taps do it too.
- On a card, the drawing and the words of the person come first. The link is still named by the number.

Do not hardcode arbitrary colors and spacing in every feature. Tokens are CSS variables in `src/index.css` exposed to Tailwind through `@theme` (the shadcn/ui convention), and utility classes reference them (`bg-primary`, `text-muted-foreground`). Component styling must remain consistent across role-specific shells.

## 16. Security and privacy on the frontend

- Clerk session/token handling through supported SDK patterns.
- Never expose secrets or privileged backend credentials in the app bundle.
- Avoid storing sensitive complaint/evidence content in logs, crash reports, or analytics.
- Do not keep tokens or sensitive data in `localStorage`/`sessionStorage`; rely on Clerk's session handling. Set a strict Content Security Policy at the static host.
- Clear user-specific cache on logout or organization/identity changes.
- Prevent cross-account leakage when switching users.
- Backend authorization is mandatory for all protected resources and actions.
- UI permission checks are convenience only.
- Use safe rendering for user-supplied content; avoid rendering arbitrary HTML.
- Do not log raw prompts, transcripts, attachments, or tool payloads by default.

## 17. Performance

- Paginate conversation history and large lists.
- Load messages and operational data in pages. Add a virtualized list only when measurements show a need (ADR 0009).
- Avoid unnecessary rerenders during streaming; batch text updates where practical.
- Optimize image previews and evidence thumbnails.
- Lazy-load route modules (React Router `lazy` / dynamic `import()`), so customers and technicians do not download admin code.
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

### End-to-end tests (Playwright, phone and desktop viewports)
- Login and role bootstrap, with the local sign-in (ADR 0007). Tests never contact the real Clerk.
- Each test follows one person on the screen. `e2e/others.ts` does what other people do in the meantime, through the API. Each test makes its own complaint and ends it, because a technician can only have a few open jobs.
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
- On a server `/config.js` has the Clerk key for the browser, and on your own computer `.env.local` (`VITE_` prefix). Never secrets.
- Feature flags for unfinished capabilities.
- No production data in test fixtures.
- Immutable, content-hashed builds. The files of older versions stay on the server for 30 days, so an open tab goes on working after a release.
- Service-worker update policy (prompt to reload) once the PWA is enabled.
- Release checklist and environment verification.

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
- Desktop layouts for admin screens. The setup import wizard and long setup lists are the first candidates (§6.4).
- When to enable the PWA (manifest, service worker) and how far Web Push covers iOS users.
- Whether a native wrapper (Capacitor) is ever needed for technicians.
- Exact offline draft/evidence scope.
- Push notification strategy and supported notification actions.
- Attachment type/size constraints and upload mechanism.
- Voice input and speech-to-text requirements.
- Localization and RTL requirements.
- Whether shared API/design packages justify a monorepo.

## 24. Recommended baseline

Start with:

**React + Vite + TypeScript (strict) + React Router + Tailwind CSS v4 + shadcn/ui + Clerk + TanStack Query + React Hook Form + Zod + Vitest/Testing Library + Playwright.**

Keep the architecture feature-oriented and API-first. Build a chat-first experience with structured operational screens where they are more effective. The frontend remains a client of backend use cases; the backend owns authorization, business state, and lifecycle orchestration.
