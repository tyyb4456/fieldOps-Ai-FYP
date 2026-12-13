# ADR 0007 — API contract and frontend foundation decisions

- **Status:** Accepted (2026-12-13)
- **Date:** 2026-12-13
- **Deciders:** Project owner
- **Related docs:** Doc 04 §6, §7; Doc 09 §7, §10, §11, §12, §25, §26.8, §27; Doc 10 §6, §9, §20; Doc 11 §18; Doc 12
  Phases 4, 4.5, 11; ADR 0001, ADR 0003, ADR 0005, ADR 0006

## Context

Phase 4 puts the first real screens on top of the lifecycle of Phase 3. Some screens in Doc 12 need parts that do not
exist yet (file storage, notifications, chat), and the API did not say everything that a screen needs to know: which
actions a person may take on a job, a review, or a question, and what an error looks like.

Phase 4 is built in six parts: A (backend), B (typed client and test setup), C (shells and navigation), D (customer),
E (admin), F (technician and the exit criteria). Each decision names the part that builds it.

## Decision

### Scope

1. **Evidence upload moves to Phase 4.5.** It starts there with a storage interface and a local folder; a cloud provider
   comes later. Phase 4 shows no upload button, and `evidence_ids` must be empty. The point "Evidence capture/upload" of
   Doc 12 Phase 4 is therefore not met in Phase 4.
2. **There is no notifications page yet.** Each home shows "Needs your attention" from real records: questions and
   confirmations (customer), pending reviews (admin), new jobs and questions (technician). Nothing is marked as read.
   Notifications stay in Phase 11.
3. **`GET /me/assets` is built now**, not in Phase 4.5, because the complaint form needs it. The form also offers "My
   equipment is not on the list". (A, D)
4. **The structured form is the main way to report a problem** until the chat exists (Phase 6).
5. **The assignment screen comes now**, with eligible and not eligible technicians and the reasons. Releasing a
   technician and changing priority and severity are included. Editing the required skills of a job waits for
   Phase 4.5. (E)
6. **Not shown:** conversations, assistant, schedule, and knowledge, because nothing stands behind them yet.

### The backend says what is possible

7. **`allowed_actions` is everywhere a person can act:** on complaints, work orders, reviews, and information requests.
   The values come from the transition policy in the domain, so the app has no rules of its own. The use cases check
   again. (A)
8. **Admins have their own action names.** `cancel_as_admin` and `mark_duplicate` are not `cancel`, because a person who
   is an admin and a customer gets both and the two do different things. `update` means that priority and severity can
   change. `report_again` tells a customer that a completed complaint cannot be reopened any more, but a new complaint
   can follow it up. (A)
9. **A person with several roles** works in one area at a time. Lists can be limited to what belongs to that area:
   `mine` for complaints and `addressee` for questions. This is a filter and gives no access. (A, C)
10. **One shape for errors.** Every error that is about an input has `details.fields` with `field` and `problem`. The
    OpenAPI document describes the real error envelope. State errors have `current_status`; the app reloads the record to
    see the new `allowed_actions`. (A)
11. The app sends an `Idempotency-Key` with every change. `PATCH` and `PUT` do not read it, because repeating them with
    the same `expected_version` changes nothing a second time. (B)

### The typed client and the tests

12. **The OpenAPI document is the contract.** The backend writes `openapi.json`, `openapi-typescript` makes the types
    from it, and both are committed. CI makes them again and fails if something differs. `openapi-typescript` needs
    TypeScript 5, so it lives in a small package of its own beside the app, which uses TypeScript 7. (B)
13. **Local sign-in for trying and testing.** A separate start command lets a person choose one of the demo people.
    The backend still checks real signed tokens, but with a local key. The code stays outside `app/` and outside the
    production build, and a test checks that. It uses the separate database `fieldops_demo`, never the development
    database. Playwright uses the same mode with a temporary database. (B)
14. **New packages:** `openapi-fetch`, `openapi-typescript`, `react-hook-form`, `zod`, `@hookform/resolvers`, `sonner`,
    `msw`, `@playwright/test`, `@axe-core/playwright`. There is no Zustand: server data is in TanStack Query, and what
    is left is small.

### How the app behaves

15. The areas are `/customer`, `/admin`, and `/technician`, with a switch for people with several roles and a page for
    people with none.
16. With several organizations, the choice is kept for the browser tab only and deleted on sign-out. The backend checks
    it with every request.
17. Cached data is separate per person and organization, and deleted on sign-out and on every change of either.
18. After an approval, the screen says that the next step runs in the background, and refreshes by itself.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Build uploads in Phase 4 | Meets Doc 12 as written | Needs a storage decision, file checks, and access rules first | Too much for a phase about screens |
| Show a notifications page from records | Looks complete | Pretends that something was sent and read | Phase 11 builds the real thing |
| Let the app derive actions from the status | No change to the backend | Two places with the same rules, and one of them wrong | The backend decides |
| Write the client types by hand | No generator | They drift from the API | CI can check generated ones |
| TypeScript 5 for the whole app | One package | A step back for the app because of one tool | The generator gets its own package |
| Test with a real Clerk development instance | Closer to production | Needs keys and network in CI | Tests never contact Clerk |

## Consequences

- **Positive:** a screen never offers something the backend refuses for a known reason, and a change to the API that the
  app does not know about stops CI.
- **Negative / risks:** `allowed_actions` is true at the moment of reading. Somebody else can be faster, so every screen
  must handle `409`. The generated files must be made again after each change to the API.
- **Follow-up work:** Phase 4.5 adds evidence storage and upload, and editing of required skills.

## Documents updated

- Doc 09 §7, §10, §11.2, §12, §25.1, §26.8, §27 — errors, filters, actions, new endpoints.
- Doc 12 Phases 4 and 4.5 — parts, and what moved.
- `00_changelog.md` — revision 2.8.
