# ADR 0012 — Admin Agent and operational conversations decisions

- **Status:** Accepted (2026-12-22)
- **Date:** 2026-12-22
- **Deciders:** Project owner
- **Related docs:** Doc 03 §4.5, §10; Doc 04 §9; Doc 05 §5.5, §5.6, §8.1; Doc 06 §2.2; Doc 09 §13.1, §15,
  §25; Doc 11; Doc 12 Phase 8; ADR 0010, ADR 0011

## Context

Phase 8 gives admins an assistant: a general conversation about the work of the whole organization, and
conversations about one complaint. It reuses the runtime of the Customer Agent (ADR 0010): one factory,
`run_tool`, the limits, and the cards that a person confirms.

The phase is built in four parts:

- **A.** The admin conversation and the tools that read, the query endpoints of Doc 09 §25.1, and
  `GET /complaints/{id}/technician-recommendations`.
- **B.** Deciding reviews in the chat, with cards that the admin confirms.
- **C.** Assigning, reassigning, and changing the permitted fields of a complaint, with cards.
- **D.** The evaluation of summaries and of the safety of actions, and the check of the exit criteria.

The owner accepted the plan and its 10 recommendations on 2026-12-22. The four questions of the plan were
not answered; the defaults that the plan proposed were used (decisions 11 to 14). Each decision names the
part that builds it.

## Decision

### Accepted recommendations

1. **No decision without a click.** The model only prepares a card; a written "yes" confirms nothing
   (ADR 0010, decision 4, also for admins). (B, C)
2. **One open card per chat**, as for customers. Several decisions are several cards, one after another.
   (B, C)
3. **Reassigning is two steps:** release the technician, then the normal assignment review. The cap of 3
   and the manual selection stay. (C)
4. **Comments for a rejection or a question** are in the admin's words, and the card shows them whole.
   (B)
5. **A technician is named by `technician_id`** in arguments, as equipment is for customers. The results
   carry it, and the use case checks it. (A, C)
6. **What the agent sees:** names of customer accounts and of technicians, because assigning needs them;
   never email addresses, phone numbers, or site addresses. (A)
7. **The recommendations endpoint** returns the ranking of now, with the rules of the recommendation, and
   what the workflow saved: its version, attempt, and time. (A)
8. **The query endpoints of Doc 09 §25.1 are built, without new screens.** (A)
9. **A general conversation never starts or resumes a lifecycle** (Doc 06 §2.2). Only the decisions it
   confirms write outbox events. (A, B, C)
10. **The token limits stay** as they are, for the server and for each person. Without a model or a key,
    the admin's chat is hidden, as the customer's is. No real model calls in Phase 8. (A)

### Defaults for the open questions

11. **There are no deadlines in the app.** "Overdue", "aging", and "old" mean: open, and in the same status
    for more than a number of hours that the person gives (1 to 720, 48 when left out). Targets for each
    priority would be numbers of the owner, and can replace this later. (A)
12. **"Blocked" has three reasons:** an assignment review waits and nobody is eligible; the complaint's
    newest workflow run failed, or the reconciler has found it stalled and it has not moved since; or the
    customer has not answered a question for the given hours. The technician's blockers follow in
    Phase 9. (A)
13. **The query endpoints are built** without screens (recommendation 8). (A)
14. **Decisions are also possible in a chat about one complaint**, but only for that complaint, as in
    the customer's chats. (B, C)

### Decisions made while building Part A

15. **`complaints.status_changed_at`** (migration 0024): when the complaint got its current status, set in
    the same transaction as the status history row (it has the transaction's time; the row has the
    clock's time, a few milliseconds later). Old complaints get the time of their newest history row.
    Changing a priority or another field does not change it. An index on (organization, status, time)
    serves the lists. Counting from the history would need a grouped subquery for each list.
16. **The query use cases live in `app/application/operations/queries.py`**, behind one port,
    `OperationalQueries` (`uow.operations`). They read complaints and work orders through the visibility
    rule of the repositories, so only an actor with the right to all complaints finds anything. They
    change nothing. `GetTechnicianRecommendations` reads the open work order without a lock
    (`WorkRepository.open_for` locks it for the use cases that change it).
17. **"Unassigned"** is the status `approved`, `investigation_in_progress`, or
    `pending_assignment_approval`: a work order exists or is being made, and nobody has the job.
18. **The statistics** count the open complaints by status, priority, and severity (also with 0, and
    `not_given` for no severity), and the complaints reported, completed, cancelled, and rejected in the
    last 1 to 90 days. Completed and rejected are counted by `status_changed_at`, cancelled by
    `cancelled_at`.
19. **A tool needs permissions** (`AgentTool.permissions`). The factory filters the tools of each model
    call with the person's permissions, `run_tool` refuses the others as `UNKNOWN_TOOL`, and the responder
    neither shows nor saves a call of one, as for a name that the model made up. The use case still checks
    its own permission.
20. **One profile for each role.** The role of the conversation chooses the agent (`admin-1` or the
    customer's). The admin's first look is `get_operational_summary` in a general conversation and
    `get_complaint_details` in one about a complaint; complaints named in the message are looked up as
    for customers (ADR 0010, `customer-8`).
21. **The results use the words of the admin's screens** (`admin_words.py`, compared with
    `frontend/src/features/admin/words.ts` by a test), next to the code that the filters take. A status
    in words ("Pending assignment approval") is understood as an argument.
22. **Times are in UTC with hours** (`2026-12-22 08:15 UTC`), and lists say how many hours something has
    waited. Admins ask about hours, and the model should not calculate them.
23. **Lists have at most 10** and `there_are_more`. The ranking shows the best 5 and 5 who cannot take the
    job, with their reasons in words.
24. **The rules `admin-1` say that the agent cannot change anything yet** and send the admin to the review
    page. Parts B and C change this.
25. **The chat names each new tool** while it works (`frontend/src/features/conversations/words.ts`), and
    tools that begin with `list_` count as tools that only read.

## Consequences

- An admin can ask about the work of the organization in a general chat, and every number comes from the
  records through the same use cases as the endpoints.
- The admin's chat appears as soon as the agent answers for admins (`me.chat_areas`).
- A new status, a new review type, or a new reason for "blocked" needs words for the agent; a test fails
  without them.

## Real model calls

None in Phase 8 so far.

| Date | Part | Model | Calls | Tokens | Why |
|---|---|---|---|---|---|
| — | — | — | 0 | 0 | — |

## Not done in Part A

- Decisions, assignments, releases, and changes in the chat (Parts B and C). The canonical names
  `record_review_decision` and `record_assignment_decision` do not exist for the model yet.
- The evaluation (Part D). The rules `admin-1` were never tried with a real model.
