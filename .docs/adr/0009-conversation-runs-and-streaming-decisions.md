# ADR 0009 — Conversation, run, and streaming decisions

- **Status:** Accepted (2026-12-15)
- **Date:** 2026-12-15
- **Deciders:** Project owner
- **Related docs:** Doc 03 §4.4, §10; Doc 04 §7, §8; Doc 08; Doc 09 §8, §9; Doc 10 §8; Doc 11; Doc 12 Phase 5; ADR 0003,
  ADR 0005, ADR 0007

## Context

Phase 5 builds the chat without an assistant that thinks: conversations, messages, runs, streaming, and the screens. The
agents follow in Phase 6, and they must find everything else ready. No model is called in Phase 5, and no new package is
needed. The documents were written before the code and left some points open or contradicted each other.

The phase is built in four parts:

- **A.** Conversations in the backend: open, list, read, rename, history, and who may see them.
- **B.** Sending a message, runs, streaming, cancel, reconnect, try again.
- **C.** The chat screens for all roles.
- **D.** Cards, and the check of the exit criteria.

Each decision names the part that builds it.

## Decision

### Conversations

1. **A conversation belongs to the person who opened it.** Nobody else reads it: not a colleague of the same customer
   account, not another admin. They get the same 404 as for a conversation that does not exist. What others must know is
   in the complaint, its notes, and its timeline. (A)
2. **It also belongs to one role.** A person who is an admin and a customer has one for each role about the same complaint,
   so the unique indexes contain `role_context`. The app says in which area the person is (`area`). The server only
   accepts a role that the person has, and people with several roles must say it. (A)
3. **In that conversation the person has only the rights of that role** (`ActorContext.in_role`). Otherwise an admin would
   reach the complaints of other customers in a customer's conversation. (A)
4. **Access is checked on every request, never remembered.** Who loses a role or leaves a customer account no longer sees
   those conversations. A technician who loses a job can still read the conversation about it, but not write in it or
   rename it. After finishing a job it stays as it was. (A)
5. **Customers have the scope `complaint`, technicians `work_order` and `general`, admins `complaint` and `general`.**
   `knowledge` is refused until the knowledge base exists (Phase 10). (A)
6. **Opening is get-or-create** for a complaint or a job. `general`, and a customer's new problem, always create a new one.
   Two requests at the same moment get the same conversation, through the unique index. (A)
7. **The server makes the title,** for example "Complaint FO-12", when it is read, and the person can give it a name. The
   name is the only thing that can be edited, with `expected_version`. Conversations are not deleted or archived in the
   MVP. (A)
8. **`last_activity_at` orders the list,** not `updated_at`, which also changes with a new name. A new message changes
   `last_activity_at` without a new `version`. Otherwise a person could not save a name while an answer arrives. (A, B)
9. **`agent_thread_id` is the key of the agent's own memory.** The server makes it, it is the ID of nothing else, and the
   API never shows it. (A)

### Runs and streaming

10. **Each message of a person starts one run,** with its own record. A conversation has at most one active run, another
    message gets a 409. (B)
11. **A run works in a background thread of the API process,** not in Celery, and it does not depend on the request. Closing
    the tab does not stop it. (B)
12. **Every event is saved with a number, and the stream only reads them.** After a broken connection the app names the last
    number and gets the rest, so nothing is lost or doubled. Events are deleted after 24 hours. The messages stay. (B)
13. **A run that shows no sign of life for 30 seconds is `interrupted`.** It never starts again by itself. The person can try
    again. (B)
14. **Routes stay plain `def`** (ADR 0003). Only the generator of the stream is `async`, and a test lists what may be. (B)
15. **Until Phase 6 a stand-in answers.** It says that it is one, only looks things up, and is refused in production. (B)
16. **Only the `Idempotency-Key` protects a repeated message.** There is no second `client_message_id`. (B)

Details that were settled while Part B was built:

- Sending and trying again answer with the stream itself. Every error comes before it, as normal JSON.
- There is one way to end a run, for all reasons. It puts the message together from the saved events, so the
  history cannot differ from the stream. It also works while the thread hangs, so stopping is immediate.
- An answer always becomes a message, also an empty or broken one. The history then shows that there was a try.
- When the API stops in the normal way, its runs are `interrupted` at once and not after 30 seconds.
- The limit per hour counts runs. Trying again costs as much as a new message.
- A general conversation without a name shows the beginning of its first message. It is made when it is read, like
  the other titles.
- The chat is off by default (`CHAT_RESPONDER`), and `/me` says whether it is on.

### Screens

17. **No package for shared state or for long lists.** Pages of messages are enough, and nothing needs Zustand yet. (C)
18. **The report form stays the main way to report a problem** until the Customer Agent exists. The API can already open a
    conversation about a new problem, but no button leads there. (A, C) *Since Phase 6, Part D, there is a button. The form is
    still the main way (ADR 0010, decision 9).*

Details that were settled while Part C was built:

- The text stays in the field until the server has the message. It is not shown as sent before that.
- Drafts and running answers stay in memory while the person looks at other pages. A reload, signing out, and another
  organization clear them. An answer goes on at the server.
- The app follows an answer that was started in another tab or before a reload, from its first event.
- On a tablet the list and the chat are two pages, as on a phone. Beside the navigation there is no room for both.
- Profile is in the top bar for admins on a phone, also while the chat is off, so that it does not move.

### Cards

19. **A card is saved in the same transaction as the change that it shows,** and only in conversations that exist. (D)

Details that were settled while Part D was built:

- A card has a real foreign key to what it shows, and only its title is saved. The rest is read each time with the rights
  of the conversation's role. A copy of the text would go on showing what a person may no longer see.
- A status card belongs to one entry of the status history. Not every change has one: inner steps are left out, and when a
  question is asked, its card says it already.
- The request to cancel does not change the status, so it has a card of its own kind, linked to the review.
- Customers get status cards and questions, technicians only questions, and admins nothing that is saved.
- Pinned cards belong to the conversation and not to the page of messages, which is loaded only when there is a new one.
  In Phase 5 they only link to the review.
- The first opening locks the complaint, like everybody who asks a question. So no question falls between the two.
- The lock order is: complaint, conversation, run.
- Going back from 0017 deletes the cards. What they show stays in its own tables.

### Migrations

20. **0015** changes `conversations` (A), **0016** adds runs and their events (B), **0017** adds cards (D).

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Everybody of a customer account shares the conversation | Colleagues see what was said | People write differently when others read along, and admins would be next | What matters is in the complaint |
| Take the role from the linked item | Nothing to send | A person with two roles has no clear answer | The app knows its area |
| Save the automatic title | It can be searched like the others | It is wrong when the reference changes, and cannot be told from a name | It is made when it is read |
| Runs in Celery | Survive a restart of the API | Tokens need Redis to come back, and slow lookups block other work | A thread and saved events are enough for the MVP |
| WebSockets | Both directions | Another protocol to secure and to test | SSE is enough for answers |

## Consequences

- **Positive:** an agent only has to replace the stand-in. Conversations, access, streaming, and screens stay.
- **Negative / risks:** an answer is lost when the API restarts, and the person has to try again. Nobody but the person can
  read a conversation, so support needs another way if it must ever do that.
- **Follow-up work:** how long conversations are kept (Doc 03 §12); `knowledge` (Phase 10).

## Documents updated

- With Part A: Doc 03 §4.4, §10; Doc 04 §7; Doc 09 §8.1 to §8.3; Doc 10 §3, §8.3, §17; Doc 12 Phase 5.
- With Part B: Doc 03 §4.4, §14; Doc 08 §15; Doc 09 §4.1, §8.1 to §8.4, §9, §24; Doc 10 §7.5; Doc 11 §14.3, §17.2;
  Doc 12 Phase 5.
- With Part C: Doc 10 §6, §6.2, §7.5, §8.3, §9; Doc 12 Phase 5.
- With Part D: Doc 02 §2.28; Doc 03 §4.4; Doc 08 §14.1, §14.3; Doc 09 §8.3, §9; Doc 10 §6.5, §7.6; Doc 12 Phase 5,
  §10.1, §10.2.
- `00_changelog.md` — revisions 2.19 to 2.22.
