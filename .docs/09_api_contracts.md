# 09 --- API Contracts

## 1. Purpose

This document defines the communication contracts between the FieldOps
AI frontend, FastAPI backend, conversational agent runtime, business
application services, lifecycle workflow, and external integrations.

API contracts should expose stable product capabilities and business
operations. They should not expose internal implementation details such
as raw database schemas, LangGraph node names, Celery task IDs, agent
checkpoint contents, or repository interfaces.

## 2. Contract principles

1.  **Authenticated identity comes from Clerk verification.**
    Client-supplied actor IDs, roles, or permissions are never
    authoritative.
2.  **Authorization is enforced in the backend.** UI permission checks
    improve UX but do not secure APIs.
3.  **Business operations are application use cases.** REST handlers and
    agent tools call the same application layer.
4.  **Conversation is not business state.** A chat message does not by
    itself change complaint status.
5.  **Agent tool calls are internal capability contracts.** They are not
    automatically public HTTP endpoints.
6.  **Lifecycle progression is event-driven.** APIs persist decisions or
    operational updates; outbox events trigger asynchronous workflow
    execution.
7.  **PostgreSQL is authoritative.** Status and decisions are read from
    business records, not generated text, Celery results, or graph
    checkpoints.
8.  **Mutations require idempotency and concurrency controls.**
9.  **API responses are versioned and typed.** Errors and event payloads
    follow predictable schemas.
10. **Sensitive data is scoped.** Return only the information the caller
    is authorized to access.

## 3. API base and versioning

Proposed public API prefix:

``` text
/api/v1
```

Versioning is at the API boundary. Additive optional fields may be
introduced compatibly. Breaking contract changes require a new version
or a controlled migration.

The initial API may be organized into routers: - `/me` -
`/conversations` - `/complaints` - `/reviews` - `/assignments` -
`/work-orders` - `/technician` - `/admin` - `/knowledge` - `/uploads` -
`/operations` - `/notifications` (§28)

The exact endpoint set should be driven by frontend use cases and
integrations. Do not create endpoints merely to expose every internal
entity.

## 4. Authentication contract

Frontend authenticates through Clerk. Requests include the Clerk-issued
bearer token:

``` http
Authorization: Bearer <clerk_session_token>
```

FastAPI verifies the token and resolves it to an internal user and
trusted request context.

The backend context may include: - internal actor ID - verified Clerk
subject - effective role/permissions - active organization and customer-account scope - request/correlation ID - authenticated session context

Clients must not pass role, actor identity, or permission fields as
trusted values in request bodies.

### 4.1 Bootstrap: current user and memberships

``` http
GET /api/v1/me
```

Returns the internal user ID, display profile, organization memberships,
the active organization, effective roles, permission hints for the UI
(never authoritative), customer accounts the user may act for, and the
technician profile ID if any. `chat_areas` lists those of the person's roles in
which somebody answers in the chat; in the others the app does not show it. The client calls it after sign-in and
when the active organization changes. Authorization is still enforced
server-side on every request.

On the first request with an unknown Clerk subject, the backend links a
matching pending invitation (Doc 04 §5). If there is none, it creates no
user and returns `403 ACCOUNT_NOT_PROVISIONED` (§26.1).

If the person belongs to several organizations and sends no
`X-Organization-Id`, `active_organization_id` is `null` and the roles and
permissions are empty. The client shows a choice and calls `/me` again
with the header.

## 5. Common request headers

Recommended headers:

``` http
Authorization: Bearer <token>
Content-Type: application/json
Idempotency-Key: <required-for-sensitive-mutations>
X-Organization-Id: <active organization; optional if the user has one membership, otherwise required except for /me>
```

The server makes the request ID itself, for every request, and returns it
in the header `X-Request-ID` and in errors. It is also in the logs, the
audit, and the events and tasks that follow. An `X-Request-ID` that a
client sends is ignored and not saved (ADR 0016): it could hold a name,
and two requests could share it.

**Health.** `GET /health/live`, `/health/ready` and `/health/background`
need no sign-in. The last one says how the background work is, in one
word: `{"status": "ok"}`, `"warning"`, or `"critical"` with 503. It can
be 30 seconds old.

Idempotency keys are required or strongly recommended for operations
that create records, make decisions, upload/submit evidence, or may be
retried after uncertain outcomes.

## 6. Common response envelope

Successful REST responses generally return the resource or operation
result directly in a stable schema. Avoid wrapping every response in
multiple nested generic envelopes without a clear need.

Example resource:

``` json
{
  "complaint_id": "cmp_01...",
  "display_reference": "FO-1042",
  "status": "pending_admin_review",
  "created_at": "2026-11-29T08:30:00Z"
}
```

Mutation responses should include: - operation/result identifier where
useful - resource identifier - confirmed outcome - current
status/version if relevant - server timestamp

A response indicates only what the backend operation confirmed. It
should not imply that an asynchronous workflow has completed when only
an event has been dispatched.

## 7. Error contract

Use consistent HTTP status codes and structured error details.

Illustrative schema:

``` json
{
  "error": {
    "code": "COMPLAINT_STATE_CONFLICT",
    "message": "This complaint is no longer awaiting review.",
    "details": {
      "current_status": "approved"
    },
    "request_id": "req_..."
  }
}
```

Recommended status mapping:

  -----------------------------------------------------------------------
  HTTP                                Use
  ----------------------------------- -----------------------------------
  `400`                               Invalid request structure or
                                      unsupported value

  `401`                               Missing/invalid authentication

  `403`                               Authenticated but unauthorized

  `404`                               Resource absent or deliberately
                                      concealed due to scope

  `409`                               State conflict, stale version,
                                      duplicate/conflicting operation

  `413`                               Payload/file too large

  `415`                               Unsupported content type

  `422`                               Validation failure

  `429`                               Rate limit (`RATE_LIMITED`)

  `500`                               Unexpected server failure

  `502` / `503`                       Upstream provider/service
                                      unavailable
  -----------------------------------------------------------------------

Error messages must not expose secrets, stack traces, internal prompts,
provider credentials, or inaccessible entity details.

Every error about an input names the inputs in one shape, so a form can show the
message beside the right field:

``` json
{ "fields": [{ "field": "reason_text", "problem": "..." }] }
```

A field of the body is named as it was sent. Others start with `query.` or
`header.`. `MISSING_FIELDS` also has `missing_fields`. State errors have
`current_status`, and `STALE_VERSION` has `current_version`. The OpenAPI document
shows this envelope (`ErrorResponse`) for every operation.

**Too many people.** Every request can get `503 VERY_BUSY`, when it has waited in line for 5 seconds (Doc 11 §14.4). Nothing
was done then, so the same request can be sent again, with the same `Idempotency-Key`. `details.retry_after_seconds` and the
header `Retry-After` say when, and not the same to everybody. `/health` never waits.

**Too many requests.** Every signed-in request can get `429 RATE_LIMITED`: one person may send
300 requests a minute, and some actions have a limit of their own (Doc 11 §10.6). The message says
when to try again, so it can be shown as it is. `details.retry_after_seconds` and the header
`Retry-After` have the same time in seconds, and `details.remaining` says how many are still
possible now. Without a time, waiting does not help, because more were wanted at once than an hour
allows. A refused request does not count, except where a table says so. The web app does not repeat
it by itself. Only an answer that is being streamed is read further after this time.

## 8. Conversation API

Conversations are separate records with a `scope` (`general`,
`complaint`, `work_order`, `knowledge`) and an authorized participant
scope. Entity links are optional unless the scope requires them.

### 8.1 Create or resolve a conversation

``` http
POST /api/v1/conversations
Idempotency-Key: <key>
```

Request:

``` json
{
  "scope": "complaint",
  "area": "customer",
  "purpose": "intake",
  "complaint_id": null,
  "work_order_id": null,
  "asset_id": null
}
```

`scope` is a client-requested intent (`general`, `complaint`,
`work_order`, `knowledge`), not a role or permission. `purpose` is an
optional UX tag (`intake`, `support`, `review`, `assignment_review`,
`technician_work`). The backend validates both against the authenticated
actor: customers use `complaint` scope (intake, status, support);
`general` scope is available to admins and technicians. For complaint
intake, a complaint may not yet exist; the backend links the conversation
when the customer confirms the report (§8.5). The client never submits an authoritative role,
organization ID, technician ID, or tool allowlist. Unknown fields are refused.

`area` says in which of their own roles the person is working (`customer`,
`technician`, `admin`). It can be left out by a person with one role. With
several roles it is required (`422`), and a role that the person does not have
gets a `403`. `knowledge` is refused with `422` until it is built, after the app is complete (Doc 12, Phase 10). A scope that the
role cannot open gets a `403` (Doc 04 §7), and a purpose that does not fit a
`422`. `asset_id` is only for a customer's new problem, and it must be equipment
in use of one of their accounts.

Example response:

``` json
{
  "conversation_id": "conv_01...",
  "scope": "complaint",
  "purpose": "intake",
  "area": "customer",
  "title": "New chat",
  "status": "active",
  "linked_complaint_id": null,
  "linked_complaint_reference": null,
  "linked_work_order_id": null,
  "linked_work_order_reference": null,
  "linked_asset_id": null,
  "last_message_preview": null,
  "last_activity_at": "2026-11-29T08:30:00Z",
  "created_at": "2026-11-29T08:30:00Z",
  "version": 1,
  "allowed_actions": ["rename", "send_message"]
}
```

Every endpoint that returns a conversation uses this shape. `title` is the name
that the person gave, or an automatic one: the complaint or the job, or else the
beginning of the first message (60 characters). `allowed_actions` is empty when the
conversation can only be read.

The server determines which configuration and tool set can be used.

**Resolution rule and deep links.** The endpoint is
get-or-create:

- A request with `complaint_id` or `work_order_id` returns the actor's
  existing active conversation for that entity and role (200) or creates one
  (201). Two requests at the same time get the same one.
  This is how a customer resumes the intake conversation after submitting,
  how an admin opens the chat for a complaint, and how a technician opens
  the chat for a job.
- `general` scope always creates a new conversation ("New chat").
- Intake (no linked entity) always creates a new conversation. When the
  customer confirms the report (§8.5), the backend links it to the complaint in
  the same transaction (immutable; one complaint per conversation, so a new
  problem needs a new intake conversation). Opening a chat with this
  `complaint_id` then returns the same conversation.
- Access is checked at resolve time. Notification deep links carry only
  IDs and a route (Doc 08 §14.1): the app calls this endpoint and then
  opens the returned conversation.

### 8.2 List, retrieve, and rename conversations

``` http
GET /api/v1/conversations?area=...&scope=...&q=...&cursor=...&limit=...
GET /api/v1/conversations/{conversation_id}
PATCH /api/v1/conversations/{conversation_id}
```

All three reach only the person's own conversations. Any other one is a `404`
(Doc 04 §7).

- The list has the last used first. `q` searches the names that the person gave,
  the references of the complaint and the job, and the first message where it is
  the title. `area` and `scope` are
  filters and give no access.
- `PATCH` takes `title` and `expected_version`. The title has at most 100
  characters and becomes one line. `null` or blank text brings the automatic
  name back. Errors: `STALE_VERSION`, and `CONVERSATION_READ_ONLY` (`409`) after
  the technician lost the job.

### 8.3 Retrieve conversation messages

``` http
GET /api/v1/conversations/{conversation_id}/messages?cursor=...&limit=...
```

Use pagination. Do not return messages from other conversations merely
because they share a complaint.

``` json
{
  "items": [
    {
      "message_id": "msg_01...",
      "type": "user",
      "content": "The pump stops after ten minutes.",
      "created_at": "2026-11-29T08:31:00Z",
      "run_id": null,
      "outcome": null,
      "tool_calls": []
    },
    {
      "message_id": "msg_02...",
      "type": "assistant",
      "content": "Your complaint FO-12 waits for a review.",
      "created_at": "2026-11-29T08:31:04Z",
      "run_id": "run_01...",
      "outcome": "completed",
      "tool_calls": [
        {
          "tool_call_id": "tc_01...",
          "tool_name": "get_complaint_status",
          "status": "succeeded"
        }
      ]
    }
  ],
  "next_cursor": null,
  "has_newer": false
}
```

An answer has the `run_id` that wrote it, and `outcome` says how it ended:
`completed`, `cancelled`, `failed`, or `interrupted`. Its `content` is exactly the
text that the stream has shown, also when it is only a part or empty. `tool_calls`
shows what was looked up, without arguments and results. An answer that is still
on its way is not in the list yet; it is the `newest_run` of §8.4.

The first page has the last messages, and `next_cursor` leads to the ones before
them. In every page the oldest message is first. With `after_message_id` the page
has only what came after that message. `has_newer` then says that there is more:
ask again with the last message of the page. The two cannot be used together
(`422`), and a message of another conversation is a `404`.

#### Message types and cards

Message items have a `type`: `user`, `assistant`, or `card`. Only a card has
`card` filled in, and its title is also the `content`. Cards are created only
by the backend. Everything but the title is computed at read time, so an
answered card shows its outcome with no buttons.

``` json
{
  "message_id": "msg_03...",
  "type": "card",
  "content": "We have a question",
  "created_at": "2026-11-29T09:02:00Z",
  "run_id": null,
  "outcome": null,
  "tool_calls": [],
  "card": {
    "card_type": "information_request",
    "entity": { "type": "information_request", "id": "ir_01..." },
    "title": "We have a question",
    "request": { "id": "ir_01...", "prompt": "Which room?", "status": "open", "allowed_actions": ["answer"] },
    "answer": null
  }
}
```

| `card_type` | `entity.type` | What else it has |
|---|---|---|
| `information_request` | `information_request` | `request`: the whole question as in §10.5, with its `status` and `allowed_actions`; `null` when the reader may not see it any more. `answer`: the filled-in `lines`, `answered_by`, `answered_at` |
| `status_update` | `complaint` | The complaint's `status` and `version` now, `summary` (why), and `reopen_deadline` while the customer can reopen. No actions |
| `status_update` | `approval_request` | The customer's request to cancel: its `status` and `version` now, `summary` (the customer's reason), and `reply` (the answer of the admin). No actions |
| `confirmation` | `prepared_action` | `action`: what the assistant has prepared (§8.5); `null` when the reader may not see its complaint, or the equipment of a new problem, any more |

The rights are those of the conversation's role only. A person who is an admin
too sees and does no more in a customer's chat.

**Pinned cards.** `GET /conversations/{id}` has `pinned_cards`: what waits for
an admin in the complaint of this chat, oldest first. Each has `card_type`
(`approval_request` or `assignment_review`), `entity`, `review_type`,
`review_kind`, `version`, `requested_at`, and `reason`. For everybody else the
list is empty. They are part of the conversation and not of the messages,
because the app asks for the conversation every 10 seconds, and for messages
only when there are new ones. In Phase 5 the app only links to the review.
Deciding in the chat follows in Phase 8.

Use `?after_message_id=` to fetch only new messages. In the MVP the app
refetches on push tap, on app foreground, every ~10 seconds while the chat
screen is open, and when a `card_posted` event arrives on an active stream.
A push channel (WebSocket) is post-MVP and belongs with the shared thread.

Card buttons call the same endpoints as the other screens and the agent
tools, so a tap and a typed answer produce the same result and are idempotent.
A question is answered with `POST /api/v1/information-requests/{id}/responses`.
From Phase 8 on, an approval can be decided in the chat with
`POST /api/v1/reviews/{review_id}/decision`.

### 8.4 Send a message and stream the answer

``` http
POST /api/v1/conversations/{conversation_id}/messages
Idempotency-Key: <key>
```

``` json
{ "message": "My AC in room 204 is leaking water." }
```

The text has 1 to 4,000 characters and is plain text. Unknown fields are refused.
The answer to this request is the stream of §9 (`text/event-stream`).

Each message starts one **run**: one try to answer it. In one transaction the
backend checks the access, saves the message, and saves the run with its first
event. Then the run works in the background, whether or not somebody reads the
stream. Closing the app does not stop it. The run uses the rights of the
conversation's role and checks them again for each thing that it looks up.

All errors come before the stream starts, in the normal shape of §7:

| Code | Status | When |
|---|---|---|
| `RUN_IN_PROGRESS` | 409 | An answer is still on its way. `details.run_id` names its run |
| `CONVERSATION_READ_ONLY` | 409 | The conversation can only be read (§8.2) |
| `RATE_LIMITED` | 429 | More than 60 messages in an hour (`MESSAGES_PER_HOUR`). Trying again counts too |
| `CHAT_UNAVAILABLE` | 503 | Nobody answers in this role. `/me` says so before: the role is not in `chat_areas` |

The same request with the same `Idempotency-Key` gets the stream of the same run
from its beginning, and no second message. There is no other client ID.

**Follow, stop, and try again**

``` http
GET  /api/v1/conversations/{conversation_id}/runs/{run_id}/events
POST /api/v1/conversations/{conversation_id}/runs/{run_id}/cancel
POST /api/v1/conversations/{conversation_id}/runs/{run_id}/retry
```

- `events` is the same stream again. The header `Last-Event-ID` names the last
  event that the app has, and the stream continues after it. Without the header
  it starts at the beginning. It also works after the end of the run, for 24
  hours. Then it is a `409 RUN_EVENTS_EXPIRED`, and the app reads the messages
  (§8.3), which stay.
- `cancel` stops the answer at once and returns the conversation as in §8.2. The
  text so far stays as a message. Stopping a run that already ended changes
  nothing and is no error.
- `retry` starts a new run for the same message of the person and returns its
  stream. Only the newest run can be tried again, when it failed, was
  interrupted, or was stopped. Otherwise it is a `409 RUN_NOT_RETRYABLE`. The
  earlier answer stays in the history.

Both `POST` need an `Idempotency-Key`. A run of another person, or one under the
address of another conversation, is a `404`.

**How a run ends**

| `status` | Meaning | `error_code` |
|---|---|---|
| `queued`, `running` | On its way. A process answers 8 at once, the others wait in line | |
| `completed` | The whole answer is there | |
| `cancelled` | The person stopped it | |
| `failed` | Something went wrong, or it took more than 2 minutes | `ANSWER_FAILED`, `ANSWER_TOO_LONG` |
| `failed` | The assistant does not work now, or a limit for tokens is reached (Doc 11 §14.3). The message is saved | `ASSISTANT_UNAVAILABLE` |
| `interrupted` | The server stopped while it worked | `ANSWER_INTERRUPTED` |

A run never starts again by itself. `GET /conversations/{conversation_id}`,
`PATCH`, and `cancel` show the last one, so the app can continue after a restart:

``` json
"newest_run": {
  "run_id": "run_01...",
  "user_message_id": "msg_01...",
  "message_id": "msg_02...",
  "status": "running",
  "error_code": null,
  "created_at": "2026-12-15T08:31:00Z",
  "allowed_actions": ["cancel"]
}
```

`allowed_actions` is `cancel` or `retry` or empty. While an answer is on its way,
the `allowed_actions` of the conversation do not have `send_message`.

The conversation API must not directly change a lifecycle stage. Tool
operations may persist business changes and generate events that trigger
lifecycle execution.

### 8.5 Confirm what the assistant has prepared

``` http
POST /api/v1/conversations/{conversation_id}/actions/{action_id}/confirm
POST /api/v1/conversations/{conversation_id}/actions/{action_id}/refuse
```

Both need an `Idempotency-Key` and `conversation:create`. `confirm` has the body
`{ "expected_version": 5 }`, the `version` that the card has shown. A new problem
(`create_complaint`) has no version. It has this body instead:

``` json
{
  "seen_similar_complaint_ids": ["cmp_01..."],
  "customer_account_id": null
}
```

`seen_similar_complaint_ids` are the `similar_complaints` of the card. The click
says that this is a different problem than these. `customer_account_id` is only
sent when the card has `asks_for_account`. A field that does not fit the kind is a
`422`. Nothing else can be sent: what will be saved is on the card already. Both
answer with the action, in the form that the card has in `action`:

``` json
{
  "id": "pa_01...",
  "kind": "cancel_complaint",
  "title": "Cancel complaint FO-12?",
  "state": "open",
  "end_reason": null,
  "error_code": null,
  "effect": "cancelled",
  "complaint_id": "cmp_01...",
  "complaint_reference": "FO-12",
  "complaint_status": "pending_admin_review",
  "version": 5,
  "question": null,
  "lines": [{ "key": "reason", "label": "Reason", "value": "Humne naya AC khareed liya hai." }],
  "similar_complaints": [],
  "asks_for_account": false,
  "expires_at": "2026-12-17T09:00:00Z",
  "closed_at": null,
  "allowed_actions": ["confirm", "refuse"],
  "review": null,
  "technician": null,
  "not_eligible": null,
  "job": null,
  "changes": []
}
```

`kind` is `cancel_complaint`, `reopen_complaint`, `create_complaint`, or
`answer_question`, and then `question` is what was asked. In an admin's chat it is
`decide_review` (ADR 0012): then `review` has the `id`, `type`, `kind` and `decision`
(`approved`, `rejected`, `changes_requested`) of the review, `version` is the
review's (as on the review screen), and `lines` has the admin's `comment`, if there
is one. When that decision assigns somebody, `technician` has the `id` and `name`, as they
are now. An admin's chat has two more kinds: `release_assignment` has the `technician`
who loses the job, the `job` (`id`, `reference`, `status` now), and the reason in `lines`,
and `version` is the job's; `change_complaint` has `changes`, each with `field` (`priority`,
`severity`, or `asset`), `old`, and `new` (codes, and for `asset` the name of the equipment),
and `version` is the complaint's. For `create_complaint`,
the complaint ID, reference, status, and version are `null` until it is confirmed.
While it waits, `similar_complaints` has the form of §27.2.

| `state` | Meaning |
|---|---|
| `open` | It waits. `effect` is what a click does **now**: `cancelled`, `cancellation_requested` (work has started), `reopened`, `answered`, `completed`, or `created`; for a decision `approved`, `rejected`, or `changes_requested`; for an admin also `released` or `changed` |
| `done` | It was confirmed, and `effect` is what it did |
| `refused` | The person said no |
| `ended` | Nobody confirmed it. `end_reason`: `expired` (24 hours), `replaced` (by a newer card), `not_possible` (the complaint has changed, or the equipment is not in use any more), `decided_elsewhere` (the review was decided on its page or in another chat), `released_elsewhere` (the technician was released on the page of the job or in another chat), or `technician_not_eligible` (with the reasons in `not_eligible`) |
| `failed` | It was confirmed but was not possible any more. `error_code` is the code that the form would have got. Nothing was changed |

- The click runs the same code as the form, with the rights of the person who
  clicks, and without the assistant. It also works while the assistant does not.
- The complaint and the action are saved in one transaction. For a new problem, the
  link to the conversation is saved in it too.
- `409 POSSIBLE_DUPLICATE`: a similar complaint that the card has not shown.
  Nothing was created, and the action stays open. The app loads the card again,
  which now shows it, and the person decides again.
- A second `confirm` answers with what the first one did. A click on an action
  that is closed in another way is a `409 PREPARED_ACTION_NOT_OPEN`.
- `409 STALE_VERSION`: the complaint has changed since the card was shown.
  Nothing happened, and the action stays open. The app loads the card again, and
  the person decides again. As in §27.5, a request to our team is not refused for
  an old version.
- A business rule that says no is a `200` with `state: "failed"`, because the
  card must keep it. An error on our side changes nothing, and the card stays open.
- A decision (`decide_review`) runs the use case of `POST /reviews/{id}/decision`
  (§11) in the transaction of the card: the same permission, state and version
  checks, the same audit and outbox event. A review that was decided meanwhile
  ends the card as `failed` with `REVIEW_NOT_PENDING`. Only the admin whose chat
  it is can press the buttons; for anybody else the action does not exist.
- A decision about an assignment review runs the use case of
  `POST /reviews/{id}/assignment-decision` (§13.2): the eligibility rules and the job cap run
  again. A technician who cannot take the job any more ends the card as `failed` with
  `TECHNICIAN_NOT_ELIGIBLE`, and `not_eligible` keeps the `reasons`, `missing_skills`, and
  `expired_skills`.
- `release_assignment` runs the use case of `POST /work-orders/{id}/release` (§12.2b), and only
  for the technician on the card: when they do not have the job any more, it is `failed` with
  `WORK_ORDER_STATE_CONFLICT`, also when somebody else has the job now.
- `change_complaint` runs the use case of `PATCH /admin/complaints/{id}`, and only for the fields
  on the card. When one of them has another value than the `old` one on the card, it is
  `failed` with `COMPLAINT_STATE_CONFLICT`.

**In the technician's chat (Phase 9, Part C; ADR 0013).** Every card of a technician has `job`, and `version` is the
version of the job.

| `kind` | `effect` | The click does the same as |
|---|---|---|
| `report_blocker` | `blocker_reported` | `POST /work-orders/{id}/blockers` |
| `submit_completion` | `report_sent` | `POST /work-orders/{id}/completion` |
| `answer_question` with `job` | `answered` | `POST /information-requests/{id}/responses` |
| `add_files` | `files_added` | nothing: the app has saved the files with `POST /work-orders/{id}/files` before |

`lines` has everything that is sent. `said` is the sentence in which the technician said whether it is fixed; it is
only shown. `confirm` of `add_files` is a `422 VALIDATION_FAILED`, and the card stays open, until the technician has
added a file to the job after the card was made. New values of `end_reason`: `already_blocked`, `reported_elsewhere`
(the report or the answer was sent on the page or in another chat), and `job_changed` (something was written down on the
job since, and is not on the card). A click on such a card ends it as `failed` with the `error_code` of the page. When
the job is not the technician's any more, `action` is `null`.

## 9. Chat streaming event contract

SSE uses `event:`, `data:`, and `id:` fields. Each data payload is JSON in one
line. The `id` is the number of the event in its run: 1, 2, 3, and so on without
gaps. Event names are stable.

Illustrative event stream:

``` text
event: message_started
data: {"message_id":"msg_01","conversation_id":"conv_01","run_id":"run_01","user_message_id":"msg_00"}
id: 1

event: text_delta
data: {"message_id":"msg_01","delta":"I can help "}
id: 2

event: text_delta
data: {"message_id":"msg_01","delta":"with that issue."}
id: 3

event: tool_call_started
data: {"tool_call_id":"tc_01","tool_name":"cancel_complaint"}
id: 4

event: card_posted
data: {"message_id":"msg_02","card_type":"confirmation"}
id: 5

event: tool_result
data: {"tool_call_id":"tc_01","status":"succeeded"}
id: 6

event: message_completed
data: {"message_id":"msg_01","finish_reason":"completed"}
id: 7
```

Canonical event types (this document owns the list; Docs 05, 10, and 12
reference it): - `message_started` - `text_delta` - `sources` - `tool_call_started` -
`tool_result` - `confirmation_required` (a mutation awaits the user's
confirm/cancel) - `operation_confirmed` - `operation_failed` -
`approval_pending` (an action awaits a human decision) -
`workflow_status` (user-visible workflow status change) - `agent_status`
(optional, constrained status values) - `message_completed` - `card_posted` (a backend card was added to this conversation during the stream) - `stream_error`

Built in Phase 5 are `message_started`, `text_delta`, `tool_call_started`,
`tool_result`, `card_posted`, `message_completed`, and `stream_error`, and in
Phase 10 `sources`, with these fields. The OpenAPI document shows them. The other names are reserved.
The Customer Agent does not need `confirmation_required`, `operation_confirmed`,
and `operation_failed`: what it prepares is a card (`card_posted` with the
`card_type` `confirmation`), and the answer to the click says what happened (§8.5).

| Event | Data |
|---|---|
| `message_started` | `message_id` (the ID that the answer will have), `conversation_id`, `run_id`, `user_message_id` |
| `text_delta` | `message_id`, `delta` (plain text to add) |
| `sources` | `message_id`, `sources`: what the text so far is based on, besides what was named before. Each has `title`, `version`, `page_start`, `page_end`. Empty: documents were found, and the answer names none. The saved message says whether a source still counts |
| `tool_call_started` | `tool_call_id`, `tool_name` (§15) |
| `tool_result` | `tool_call_id`, `status` (`succeeded`, `failed`) |
| `card_posted` | `message_id` (the new card), `card_type`. The app then loads the newer messages |
| `message_completed` | `message_id`, `finish_reason` (`completed`, `cancelled`) |
| `stream_error` | `message_id`, `code` (the `error_code` of §8.4), `message` (safe to show) |

### Event rules

-   `message_started` is always the first event. The last one is always exactly
    one `message_completed` or `stream_error`, and then the stream closes.
-   Every event is saved before it is sent, and the stream only reads what is
    saved. So several readers see the same, and nothing is lost or doubled.
-   A stream that closes without a last event is a broken connection, not a
    failed answer. The app asks for the rest with `Last-Event-ID` (§8.4).
-   A line that starts with `:` is a sign of life. Clients ignore it. Clients
    also ignore events that they do not know.
-   Tool arguments should not be exposed unless the UI explicitly needs
    a safe, user-visible representation.
-   Tool results should be sanitized for the current actor.
-   `operation_confirmed` is emitted only after the backend confirms the
    mutation.
-   Generated text alone is not proof of successful operation.
-   The `Idempotency-Key` prevents a second message when the app sends the
    request again.
-   Streaming should not expose internal reasoning or hidden
    chain-of-thought. Only user-facing text and safe execution
    status/events are streamed.

## 10. Complaint APIs

These APIs support authorized complaint reads and management. Customers create a complaint with the form (§10.4), or with a click on a card that the assistant has prepared in the chat (§8.5). Both run the same function.

### 10.1 List complaints

``` http
GET /api/v1/complaints?status=pending_admin_review&cursor=...&limit=...
```

Filters are restricted by the caller's authorization scope. Admins may
have broader filters according to permission; customers see only their
own eligible records. The newest come first. `priority` is `null` for
customers: it is for the people who plan the work.

| Filter | Meaning |
|---|---|
| `status` | One status |
| `state` | `open` or `finished` (`rejected`, `completed`, `cancelled`) |
| `priority` | Staff only. A customer gets `403`, because the filter would show what the list hides. |
| `q` | Part of the reference, the description, or the customer's name |
| `mine` | Only the person's own customer accounts. For a person who is also an admin. |

Each item also has `account_name`, `asset_type`, and `asset_reference`.

### 10.2 Complaint details

``` http
GET /api/v1/complaints/{complaint_id}
```

Returns role-appropriate details. The response may include: - complaint
identifier/reference - status - customer-visible description -
asset/location summary - timestamps - authorized linked work order
summary - visible timeline/events

Do not return internal notes, hidden administrative content, or
unrestricted evidence by default.

The response also includes `allowed_actions`, the closing fields, and
`related` complaints (§27.1), the customer's `notes`, and
`cancellation_request`: the last request to cancel with its `status`,
`reason` and the `answer` to it. Technicians do not get the last one.
Admins also get `pending_reviews`: the ID and type of every review of this
complaint that waits for a decision.

`content_deleted_at` is set when the words and files of the complaint are gone, 24 months after its
end or on request (Doc 03 §12). Then `description` and the other texts are empty, and the lists of
notes and files have nothing in them. Everything else is as before. Lists have the field too.

### 10.2a Read what was done

``` http
GET /api/v1/complaints/{complaint_id}/reports
```

For the customer, and for admins; `403` for technicians. `items` has one report for each
finished job, the newest first: `report_id`, `complaint_reference`, `equipment` (as it was called
then), `finished_at`, `outcome` (always `fixed`), `work_performed`, `parts_used`, `observations`,
and `files` (`FileOut`). It never says who the technician was. Admins also get a report whose job is
not finished yet, with `finished_at: null`. Jobs from before migration 0033 have none (ADR 0015).

### 10.3 Complaint timeline

``` http
GET /api/v1/complaints/{complaint_id}/timeline?cursor=...&limit=...
```

The timeline is assembled from persisted business events and records. It
is not generated from chat history or raw graph checkpoints. Each entry
says who acted: `customer`, `staff`, or `system`. Only admins see the
names of staff.

### 10.4 Fallback complaint creation (degraded mode)

Chat remains the primary intake path. When chat or the LLM provider is
unavailable (or for integrations), the app can create a complaint through
the same `CreateComplaint` use case:

``` http
POST /api/v1/complaints
Idempotency-Key: <required>
```

``` json
{
  "asset_id": "asset_01...",
  "description": "Pump stops after ten minutes of operation.",
  "symptoms": { "error_code": "E42" },
  "severity": "not_working"
}
```

Organization and actor are derived from the authenticated context, never
from the body. The customer account is the asset's. Without an asset, a
person with several accounts must choose one with `customer_account_id`,
and the backend checks their membership. `severity` is optional; a sent
`priority` is refused. The response matches the tool
result (`complaint_id`, `display_reference`, `status`). Validation, asset
ownership, idempotency, audit, the review request, and the outbox event
are identical to the tool path. It also runs the
possible-duplicate check and may return `409 POSSIBLE_DUPLICATE` (§27.3). The app shows this structured form only
when chat is unavailable or the user chooses it (Doc 10 §6.1).

### 10.5 Information requests

Requests for information from a customer or technician (Doc 03 §4.16).
Chat is the primary way to answer; these endpoints back the cards and act
as a form fallback.

- `GET /api/v1/information-requests?status=open` -- requests addressed to
  the actor (admins: the organization's). Permission
  `information_request:read`. `addressee=customer` or `technician` limits
  the list to what the person must answer in this role.
- `GET /api/v1/information-requests/{id}` -- details with field specs.
- `POST /api/v1/information-requests/{id}/responses` -- submit answers;
  requires `Idempotency-Key` and `information_request:respond`; same use
  case as the `submit_requested_information` tool.
- `POST /api/v1/information-requests/{id}/cancel` -- admin only
  (`information_request:create`). Body: `{ "reason": "..." }`, saved in
  the audit log; requires `Idempotency-Key`. After a question to the
  customer, the complaint returns to `pending_admin_review` without the
  answer. A question to the technician changes nothing else. A
  `resolution_confirmation` cannot be cancelled (`409`).

Each request has `allowed_actions`: `answer` for the person who can answer it,
and `cancel_question` for an admin.

An answered or closed request returns `409 INFORMATION_REQUEST_NOT_OPEN`.

Example request (field specs) and response:

``` json
{
  "id": "ir_01",
  "kind": "complaint_clarification",
  "prompt": "Please provide the equipment serial number.",
  "fields": [
    { "key": "serial_number", "label": "Serial number", "type": "string", "required": true }
  ],
  "status": "open"
}
```

``` json
{ "answers": { "serial_number": "SN-48213" }, "evidence_ids": [] }
```

The `resolution_confirmation` kind (Doc 03 §4.18) has the fields `outcome`
and `comment`; answering it runs the `ConfirmResolution` use case (§27.6).

A valid submission returns 201 with `status: "answered"`; an incomplete one
returns 422 with `missing_fields`. Complaint details (§10.2) and work-order
details (§12) include the actor's open requests.

### 10.6 Correct a complaint

``` http
PATCH /api/v1/admin/complaints/{complaint_id}
```

Needs `complaint:update`. Body: `expected_version` (the complaint's) and at
least one of `priority`, `severity`, and `asset_id`. Not for a `rejected`,
`completed`, or `cancelled` complaint. The asset can change only before a
work order exists, and only to an active asset of the same account.

## 11. Admin review API

Admin decisions are explicit business operations. The Admin Agent may
help initiate them through tools, and the admin UI may call the same
application use case through HTTP.

### 11.1 Pending reviews

``` http
GET /api/v1/reviews/pending?type=complaint&cursor=...&limit=...
```

Returns reviews the authenticated admin is authorized to see. `type`
accepts `complaint`, `assignment`, `report`, and
`cancellation_request` (§27.7). Complaint reviews with severity
`safety_risk` come first, then the oldest.

### 11.2 Review details

``` http
GET /api/v1/reviews/{review_id}
```

Returns the review request, related complaint, relevant
evidence/context, the customer's answers to earlier questions, current
decision status, and the review's `version`. The decision sends this
`version` back as `expected_version`.

`allowed_actions` lists the decisions that are possible now: for example no
`approve` for a `not_fixed` report or when no technician is eligible, and nothing
for a request to cancel while a report waits for its own review.

An assignment review also returns who can do the job, calculated at the
moment of the request (Doc 02 §2.29): `eligible` and `not_eligible`
technicians, each with the reasons and facts, and `warnings` such as
`no_required_skills`. The admin sees this before choosing. If nobody is
eligible, `not_eligible` shows why. These are in `technicians`, and only
while the review is pending. A report review returns the technician's
`report` and the `work_updates`. A reopen review returns `earlier_work`
(§27.7).

While a report can be accepted, `shareable_files` has the technician's files that the
customer may get with it (`FileOut`, §12.4). Otherwise it is empty.

### 11.3 Approve complaint

``` http
POST /api/v1/reviews/{review_id}/decision
Idempotency-Key: <unique-key>
```

Request:

``` json
{
  "decision": "approve",
  "comment": "Information is sufficient to proceed.",
  "expected_version": 3
}
```

### 11.4 Reject / request changes

Same decision endpoint, with an explicit decision value (these are API command verbs; the stored outcomes are `approved`, `rejected`, and `changes_requested` per Doc 03 §4.7):

- `approve` -- proceed; the workflow creates the work order.
- `reject` -- terminal; a comment is required and the customer is
  notified. The complaint status becomes `rejected`.
- `request_changes` -- a comment is required; the approval request moves
  to `changes_requested`, the complaint to `awaiting_customer_info`, and
  the customer is asked for more information. The customer's reply reopens review as a new request version (Doc 06 §5.2). The same transaction creates the `complaint_clarification` information request addressed to the customer, with the admin's comment as its prompt (§10.5).

``` json
{
  "decision": "request_changes",
  "comment": "Please provide the equipment serial number and clearer evidence.",
  "expected_version": 3
}
```

### 11.5 Decision response

``` json
{
  "review_id": "rev_01",
  "decision_id": "dec_01",
  "decision": "approve",
  "status": "recorded",
  "complaint_id": "cmp_01",
  "complaint_status": "approved",
  "workflow_resume": "scheduled",
  "recorded_at": "2026-11-29T08:45:00Z"
}
```

`workflow_resume: scheduled` means a durable event was recorded for
asynchronous execution. It does not mean the next workflow stage has
already completed.

**In the admin's chat (Phase 8, Part B; ADR 0012).** The Admin Agent can prepare
these decisions with `record_review_decision` (§15), but it never decides: it puts a
card into the chat, and the admin's click (§8.5) runs the same use case as this
endpoint, with the same checks, audit and outbox event. Assignment reviews have their
own tool and endpoint (§13.2).

A review that was already decided returns `409 REVIEW_NOT_PENDING`.

**Report reviews** use the same endpoint with `approve` and
`request_changes`. `approve` finishes the work order through the workflow.
For a `not_fixed` report it returns `409 REPORT_NOT_FIXED`. With `approve`, the body can have
`customer_report`: what the customer reads of the report (ADR 0015).

``` json
{
  "decision": "approve",
  "expected_version": 3,
  "customer_report": {
    "hidden_work": [1],
    "hidden_parts": [],
    "shown_observations": [0],
    "file_ids": ["01990000-0000-7000-8000-000000000001"]
  }
}
```

The numbers are places in `work_performed`, `parts_used` and `observations` of the review's
`report`, from 0. Without `customer_report`, the customer reads the work and the parts, and no
observations or files. A place or file that is not there, a report without any line of the
work, and `customer_report` with any other decision are `422`. The same decision saves the
report for the customer (§10.2a), and it cannot be changed later.
`request_changes` needs a comment, which becomes the `report_correction`
question to the technician; the customer does not see it. `reject` is not a
decision for a report and returns `422`. Assignment reviews have their own
endpoint (§13.2).

Backend checks: - authenticated actor and permission - review/complaint
scope - current review status - expected version / optimistic
concurrency - allowed decision for current lifecycle state - idempotency
key - audit record - transactionally persisted decision and outbox event

The graph resumes from a Celery-dispatched event and reads the
authoritative decision. The API does not expose a raw "resume graph"
endpoint to clients.

## 12. Technician and work-order APIs

The Technician Agent can use tools for routine interactions, while
explicit HTTP endpoints support UI actions, uploads, and integrations.
Both paths call the same application use cases.

### 12.1 Assigned work orders

``` http
GET /api/v1/work-orders/assigned?status=active&cursor=...&limit=...
```

Only work orders the technician is authorized to access are returned.
`status` is `active` or `finished`.

### 12.2 Work order details

``` http
GET /api/v1/work-orders/{work_order_id}
```

Returns technician-authorized job scope, complaint summary, equipment
details, approved investigation, required tasks, and relevant status.

From Phase 3: the complaint, `required_skills`, the current `assignment`,
`updates`, `reports` (every version), the reader's open
`information_requests`, and the work order's `version`, which every
endpoint below sends back as `expected_version`. Admins also get
`assignment_history`. A released technician gets `404`.

From Phase 9: `investigation`, as in the assignment review (§13), or null. It is
advice only.

Also from Phase 9 (ADR 0013): `blocker`, the open one or null, and `earlier_blockers` (§12.3a);
and `report_start`, only for the technician who can send the report now: what the report form
starts with (the last report, and what was written down since, word for word) and
`missing_fields`, what a complete report still needs.

`allowed_actions` has `start`, `add_update`, `submit_completion`, `report_blocker`, and
`end_blocker` for the technician who is responsible now, and `release` and `edit_required_skills` for
an admin. The assigned list
(§12.1) has it too.

### 12.2a Start work

``` http
POST /api/v1/work-orders/{work_order_id}/start
Idempotency-Key: <unique-key>
```

Needs `work_order:update_assigned`. Body: `{ "expected_version": 2 }`. The
work order and the complaint become `in_progress`. From then on the
customer has to ask to cancel, also after a release.

### 12.2b Release the technician

``` http
POST /api/v1/work-orders/{work_order_id}/release
Idempotency-Key: <unique-key>
```

Admin (`assignment:reject`). Body: `{ "reason": "...", "expected_version": 3 }`.
The reason is saved in the audit log only. Allowed from `assigned`,
`in_progress`, and `awaiting_completion_details`, and from
`pending_report_review` for a `not_fixed` report; otherwise
`409 WORK_ORDER_STATE_CONFLICT`. A new assignment review follows.

### 12.3 Record observation

``` http
POST /api/v1/work-orders/{work_order_id}/observations
Idempotency-Key: <unique-key>
```

Request:

``` json
{
  "observation_type": "measurement",
  "description": "Discharge pressure measured during operation.",
  "value": 280,
  "unit": "psi",
  "observed_at": "2026-11-29T09:20:00Z"
}
```

The system validates the assigned technician, allowed observation type,
data schema, units where applicable, and work-order state. Measurements
should preserve raw value/unit and avoid silently converting or changing
them.

`observation_type` is `observation`, `measurement`, `work_performed`, `part_used`, or
`note`. A part is free text. Only a measurement has `value` and `unit`, and it needs both. `value`
may be sent as text, which keeps `280.10` as it is, and is returned as text.
Returns `201`.

### 12.3a Report and end a blocker

``` http
POST /api/v1/work-orders/{work_order_id}/blockers
POST /api/v1/work-orders/{work_order_id}/blockers/{blocker_id}/end
Idempotency-Key: <unique-key>
```

The first one needs a `reason` (`part_missing`, `tool_missing`, `no_access`, `not_safe`, `help_needed`, `other`) and a
`description` (1 to 1,000 characters), and returns `201`. The second one has no body. Both return the blocker:
`blocker_id`, `reason`, `description`, `reported_by`, `reported_at`, `ended_at`, `ended_how` (`by_technician`,
`released`, `reported`, `cancelled`), and `ended_by`.

Only the technician who has the job, while it is `assigned`, `in_progress`, or `awaiting_completion_details`
(otherwise `409 WORK_ORDER_STATE_CONFLICT`). The status and the version of the job do not change. A second open
blocker is `409 ALREADY_BLOCKED`; one that has ended is `409 BLOCKER_NOT_OPEN`. A release, a complete report, and a
cancellation end it too.

### 12.4 Photos and files

One request uploads one file, as `multipart/form-data` (ADR 0008 §15). Nothing goes to a
storage service directly, and there are no signed links: every download is a request to
the API, with the same checks as every other read.

``` http
POST /api/v1/complaints/{complaint_id}/files
POST /api/v1/work-orders/{work_order_id}/files
Idempotency-Key: <unique-key>
Content-Type: multipart/form-data
```

| Part | Meaning |
|---|---|
| `file` | JPEG, PNG, WebP, or PDF, up to 10 MB. The type is read from the content, not from the name |
| `description` | Optional, at most 500 characters |
| `draft` | `true`: for a form that is sent later and names the file in `evidence_ids`. Default `false` |

- **Complaint:** the customer of the account, while the complaint is open (`allowed_actions`
  has `add_files`). After the end, only a draft for a reopening, within the reopen window.
- **Job:** the technician who is responsible now, while the work is under way (`in_progress`,
  `awaiting_completion_details`; `allowed_actions` of the work order has `add_files`). The
  customer never sees these files.
- **Limits:** 20 files per complaint (`409 FILE_LIMIT_REACHED`, `details.limit`), 60 files per
  hour and person (`FILES_PER_HOUR`, `429 RATE_LIMITED`). Another type is
  `422 FILE_TYPE_NOT_ALLOWED`, more than 10 MB is `413 FILE_TOO_LARGE`, a damaged file or a
  photo with more than 50 million pixels is `422 VALIDATION_ERROR`.
- **What is kept:** a clean copy. A photo is turned upright and loses its location and all
  other metadata. A preview of 640 pixels is made of each photo. The original name is kept
  for the screen and the download (at most 200 characters, only printable ones).
- **Repeating:** the same key with the same file gives the saved file again. When the first
  request broke off after the row was written, the repeat finishes it. A key that is used
  for another file is `409 IDEMPOTENCY_KEY_REUSED`. A file whose upload was given up is
  `409 UPLOAD_EXPIRED`: choose it again.

Response `201`, `FileOut`:

``` json
{
  "id": "uuid",
  "type": "photo",
  "content_type": "image/jpeg",
  "size_bytes": 182311,
  "file_name": "leak.jpg",
  "description": null,
  "by": "customer",
  "used_for": "complaint",
  "used_by_id": null,
  "work_order_id": null,
  "state": "available",
  "refusal": null,
  "has_preview": true,
  "created_at": "2026-12-15T09:00:00Z"
}
```

`used_for` is `complaint`, `job`, `note`, `answer`, `not_fixed`, `reopen`, `report`, or
`null` for a draft. `used_by_id` is the note, answer, review, or report that names it.

`state` is `available`, `checking` (a PDF that waits for its virus scan), or `refused` (it did
not pass; `refusal` is `virus`, `file_missing` or `encrypted`). A photo is `available` at once. Lists show all
three. The content of the other two is `409 FILE_NOT_READY` (ADR 0015).

**Forms that take files.** `evidence_ids` (at most 20) is part of a note (§27.4), an answer
(§10.5), "not fixed" and the reopening (§27.6), and the report (§12.5). Each id must be a
draft of the same person, the same complaint, and the same side, and of the same job for a
technician. It is used in the transaction of the form: after a refusal or a conflict it is
still a draft, and the form can be sent again with it. A wrong id is `422` with
`details.field = "evidence_ids"`, and so is a draft that was refused. One that is still being
checked can be used.

**Lists and downloads.**

``` http
GET /api/v1/complaints/{complaint_id}/files
GET /api/v1/files/{file_id}/content?preview=false
```

The list has `items` of `FileOut`, oldest first, and only what this person may see: admins
all, technicians the customer's files and those of their own job, customers the files
of their own side, and those of the technician that an admin shared with the report of a
finished job (§10.2a). A draft is seen by nobody until a form uses it. A file that is not
visible is `404 NOT_FOUND`, also in another organization.

The content is sent with its real type, `Content-Disposition: attachment` with a safe
name, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox; default-src 'none'`,
and `Cache-Control: private, no-store`. A PDF is never shown inline. `preview=true` gives
the JPEG preview of a photo, and `404` for a PDF.

**Unused files.** A draft that no form used within `UNUSED_FILE_HOURS` (24) and an upload
that never finished within an hour are deleted by the hourly job (Doc 08 §13.2).

### 12.5 Submit completion details

``` http
POST /api/v1/work-orders/{work_order_id}/completion
Idempotency-Key: <unique-key>
```

Request:

``` json
{
  "work_performed": [
    "Cleaned drain line",
    "Tested unit operation"
  ],
  "parts_used": [],
  "observations": ["Drain flow restored"],
  "outcome": "fixed",
  "outcome_explanation": null,
  "evidence_ids": [],
  "technician_notes": "Unit operated normally after cleaning.",
  "expected_version": 3
}
```

`outcome` is `fixed` or `not_fixed`. `not_fixed` needs an
`outcome_explanation`, and an admin cannot accept such a report (Doc 03 §4.12).

The response has `submission_id`, `submission_version`, `validation_result`,
`missing_fields`, and the new `status`. The first report may be incomplete:
the work order becomes `awaiting_completion_details` and the technician gets
a `completion_details` question. After that, an incomplete report returns
`422 MISSING_FIELDS` and is not saved. `evidence_ids` names drafts of the
technician for this job (§12.4).

This records submitted completion information. The backend validates
completeness and persists it. A workflow event may trigger completion
validation/report preparation.

The endpoint does not independently finalize the complaint unless an
explicit domain policy and authorized operation permit it.

## 13. Assignment APIs

Technician recommendation may be computed by application logic/workflow
nodes and persisted as a recommendation artifact.

### 13.1 Retrieve recommendations

``` http
GET /api/v1/complaints/{complaint_id}/technician-recommendations
```

Response includes authorized candidates, relevant skills/availability,
recommendation rationale, and version/timestamp. Do not reveal protected
personal data or unsupported ranking claims.

Built in Phase 8 (ADR 0012), with `assignment:approve`. For the complaint's open work order it returns
`technicians` (`eligible`, best fit first with `rank` and `rank_reasons`, `not_eligible`, `warnings`, in the
form of the review details), calculated now with the rules of the recommendation; `review`, the newest
assignment review of that work order (`review_id`, `status`, `version`, `attempt`, `manual_selection`);
`recommendation`, what the workflow saved for it (`recommendation_id`, `ranking_version`, `candidates` with
their rank and reasons, `warnings`, `created_at`); the `investigation`; and `calculated_at`. Without an open
work order, `work_order_id`, `technicians`, `review`, and `recommendation` are `null`. A complaint of
another organization is a `404`. The decision checks the technician again.

### 13.2 Request assignment decision

``` http
POST /api/v1/reviews/{review_id}/assignment-decision
Idempotency-Key: <unique-key>
```

Request:

``` json
{
  "decision": "approve",
  "technician_id": "tech_01",
  "comment": "Selected based on skill match and availability.",
  "expected_version": 2
}
```

Backend verifies admin permission, current recommendation/review state,
technician eligibility/availability according to business rules, and
concurrency. It persists the decision and outbox event.

`decision` is `approve` with a `technician_id`, or `reject` with a
`comment`. If the rules do not allow the technician at commit time, the
answer is `409 TECHNICIAN_NOT_ELIGIBLE` with `details.reasons`,
`missing_skills`, and `expired_skills`, and the review stays open. After
`reject`, the workflow prepares a new review.

The decision use case persists the decision and the committed assignment (eligibility re-checked at commit time) in one transaction with an outbox event. After the assignment-rejection retry cap (3, counted since the work order was created or last released), the review has `manual_selection`: the admin selects a technician via `technician_id` on this endpoint, and `reject` returns `409 MANUAL_SELECTION_REQUIRED`.

The review details (`GET /reviews/{review_id}`) of an assignment review carry what the
screen shows: the eligible technicians best fit first, each with `rank` and `rank_reasons`
(codes `expert_skills`, `preferred_skills`, `open_jobs`, `free_now`, with a count where it
counts something); `investigation` (status, reason, summary, findings, confidence, number of
searches); `attempt` (`number` and `of`); and `manual_selection`. The ranking is calculated
for the request with the rules of the saved recommendation; the decision checks again. The workflow resumes asynchronously. Do not treat the LLM's
suggestion as the assignment authority.

**In the admin's chat (Phase 8, Part C; ADR 0012).** `record_assignment_decision` (§15) prepares
the choice of a technician, or the rejection of all of them, as a card. The admin's click (§8.5)
runs the same use case as this endpoint, so eligibility, the job cap, and the manual selection
after 3 rejections are checked again. `release_technician` does the same for the release (§12.2b).

## 14. Knowledge retrieval API

Built in Phase 10, Part D, for technicians and admins. Agents do not call this HTTP endpoint: they call the same retrieval service through the knowledge tools in §15 (same pipeline, same filters).

``` http
POST /api/v1/knowledge/search
```

Request:

``` json
{
  "query": "What causes the error code E4?",
  "doc_type": "manual",
  "work_order_id": "wo_01",
  "limit": 5
}
```

Only `query` (1 to 300 characters) is required. `limit` is at most 5. With `work_order_id`, a job that
the caller may see (otherwise `404`), the equipment of that job comes first. Nobody can send an
organization, an audience or a model: any other field is refused. It saves nothing, so it needs no
`Idempotency-Key`. It is a `POST` so that no address and no log contains what somebody asked.

Customers get `403`, although they have `knowledge:read`: only their assistant searches for them, and
only in documents for customers.

The answer has `items`, the best first: `document_id`, `version_id`, `title`, `version` (the revision
of the manufacturer, or "Version 2"), `doc_type`, `section`, `page_start`, `page_end`, `excerpt` (plain
text, at most 4,500 characters, and 12,000 in one answer), `is_cut`, `equipment` (empty: for all),
`applies` (`this_equipment`, `other_equipment`, `all_equipment`; only with a job whose equipment has a
model) and `low_quality`. `identifiers_not_found` has codes that no document for this person contains;
it never says whether another organization has them. `complete` is `false` while the search by meaning
does not work, or not for all documents: exact codes are still found, and "nothing found" is then not
the same as "no document has it".

``` http
GET /api/v1/knowledge/documents/{document_id}/versions/{version_id}/file
```

The PDF as a download, without scripts and attachments (Doc 11 §7.1). Technicians get the published
version, and admins every version that passed the check and still has its file. Everything else is
`404`, also a file that could not be cleaned.

Do not expose raw embedding vectors, internal retrieval traces,
unrestricted document contents, or hidden metadata.

### 14.1 Knowledge document management (admin; `knowledge:manage`)

Built in Phase 10, Parts B and C:

- `POST /api/v1/knowledge/documents` -- a new document with its first file, as a form with two parts: `details` (JSON: `title`, `doc_type`, `audience`, `publisher`, `language`, `equipment`, `revision`) and `file`. Returns `201` with `document_id`, `version_id`, and the `operation_id` of the check.
- `POST /api/v1/knowledge/documents/{document_id}/versions` -- a newer file. `details` has only `revision`. Same answer.
- `POST /api/v1/knowledge/documents/{document_id}/versions/{version_id}/check` -- checks a file again after a check that failed. Returns `202` with a new `operation_id`. Only while the version has `check_again` in `allowed_actions`, otherwise `INVALID_STATE_TRANSITION`.
- `GET /api/v1/knowledge/documents` -- the newest first, with `q` (title, publisher, model), `status`, `doc_type`, `audience`, `cursor`, and `limit`. Each document has only its newest version, and the published one if it is another. `status` looks at these two.
- `GET /api/v1/knowledge/documents/{document_id}` -- with all versions, their status, the reason of a refusal, the latest operation, `is_ready`, `warnings`, and `allowed_actions` (`check_again`, `prepare`, `publish`, `revoke`, `delete_file`).
- `PATCH /api/v1/knowledge/documents/{document_id}` -- changes `title`, `doc_type`, `audience`, `publisher`, `language`, or `equipment` (the whole list). Needs `expected_version`; an old one is `STALE_VERSION`. A field that is not sent stays; only `publisher` can be null. After a new title, kind or model, the versions that have chunks are prepared again (Doc 07 §16).
- `POST /api/v1/knowledge/documents/{document_id}/versions/{version_id}/prepare` -- reads what is missing, cuts and embeds the text again. Returns `202` with an `operation_id`.
- `GET /api/v1/knowledge/documents/{document_id}/versions/{version_id}/text?page=3` -- one page as it was read, its `problem`, and the numbers of all pages with a problem. `text` is null while the page was not read.
- `POST /api/v1/knowledge/documents/{document_id}/versions/{version_id}/publish` -- body `{ "accept_warnings": false }`. The version can be found at once, and the one that was published before becomes `superseded`. With warnings that were not accepted: `409 WARNINGS_NOT_ACCEPTED` with `details.warnings`.
- `POST /api/v1/knowledge/documents/{document_id}/versions/{version_id}/revoke` -- body `{ "reason": "..." }`. Nobody finds it any more, at once and for good.
- `DELETE /api/v1/knowledge/documents/{document_id}/versions/{version_id}/file` -- the file of a revoked version and its text. Returns `204`, also the second time.

Every `POST` needs an `Idempotency-Key`. The two uploads take at most 50 MB (`413`) and only PDF files (`415`). An incomplete file is `422`, the same file in this organization `DUPLICATE_DOCUMENT`, and more than 20 uploads in an hour `RATE_LIMITED`. The permission is checked before the file is read. No answer contains the storage key or the hash.

What the status does not allow is `INVALID_STATE_TRANSITION`.

Documents are scoped to the caller's organization (Doc 07 §13).

### 14.2 Operation status

``` http
GET /api/v1/operations/{operation_id}
```

For user-requested long operations. So far these are the checks and the preparations of documents, for `knowledge:manage`. Returns `type` (`document_check`, `document_preparation`), `status` (`queued`, `processing`, `succeeded`, `failed`), `stage`, `problem`, `done` and `total` (pages or pieces of text of this stage), `result` (the status of the version), `refusal`, and the IDs of the document and version. `succeeded` means that it came to an end; for a check, also when the file was rejected. Technical investigation is not an operation: it is a workflow
node whose result appears on the complaint (`/complaints/{id}/...`).

## 15. Internal agent tool contracts

Tools exposed to `create_agent()` are internal capability contracts, not
necessarily public HTTP routes. Each tool is typed, narrowly scoped,
validates arguments, derives trusted identity/scope from server context,
and calls an application use case or query service.

Canonical tool inventory (this section owns tool names; Docs 05 and 12
reference it):

### Customer Agent

-   `get_customer_assets`
-   `get_my_complaints`
-   `get_complaint_status`
-   `get_complaint_details`
-   `search_customer_knowledge`
-   `get_open_information_requests`
-   `submit_requested_information`
-   `create_complaint`
-   `check_similar_complaints` (§27.8)
-   `add_complaint_note` (§27.8)
-   `cancel_complaint` (§27.8)
-   `reopen_complaint` (§27.8)

`get_customer_assets` reads the same query service as `GET /api/v1/me/assets`
(§26.8).

The tools that read are built (ADR 0010):

| Tool | Arguments | Result |
|---|---|---|
| `get_my_complaints` | `finished` | At most 10, and whether there are more |
| `get_complaint_status` | `reference` | Only the status and its dates |
| `get_complaint_details` | `reference` | What the customer sees on the page: the problem, equipment, the last 5 notes and changes, open questions (and whether their card is in another chat), and the buttons |
| `get_open_information_requests` | none | At most 10, for all complaints of the customer |
| `search_customer_knowledge` | `query`, `limit` | Only documents for customers; below |
| `get_customer_assets` | `search` | At most 10, each with its `asset_id` |
| `check_similar_complaints` | `asset_id` | As in §27.2 |

Every argument can be left out. Then it is the complaint or the equipment of
this chat. `get_complaint_details` and `get_my_complaints` also say what became of
the last three cards that the assistant has prepared in this chat. Long texts are cut. The results have no names of people and no
addresses, and a status is in the words of the app.

The tools that do something (ADR 0010). The first four only **prepare**: they put a
card into the chat, and the customer confirms it (§8.5).

| Tool | Arguments | What it needs |
|---|---|---|
| `create_complaint` | `description`, `asset_id` or `not_in_the_list`, `since_when`, `where`, `error_code`, `how_bad`, `follow_up_of`, `different_from` | A chat without a complaint, and equipment in use |
| `cancel_complaint` | `reference`, `reason` | The status allows to cancel, or to ask for it |
| `reopen_complaint` | `reference`, `reason` | The complaint can be reopened now |
| `submit_requested_information` | `reference`, `answer`, `fixed` | A question that waits for the customer. `fixed` is only for "Is it fixed?" |
| `add_complaint_note` | `reference`, `text` | Saves at once. `text` is an exact part of a message that the customer wrote in this chat |

For `create_complaint`, only `description` is required, and the equipment, unless
the chat was opened for one. `description` is one text: one or more exact parts of the
customer's messages, each on its own line. No tool asks for a list (ADR 0010). `since_when`, `where`, and `error_code` are such parts too, and
they are saved as symptoms. `different_from` has the references of similar
complaints that the customer has called another problem. If there are others, the
tool prepares nothing and returns `similar_complaints`. `follow_up_of` is a completed
complaint that cannot be reopened any more. The account is never an argument.

`reference` can be left out. In a chat about one complaint, only this one can be
changed. A question is named by its complaint, because a complaint never has two
open questions to the customer. A message gives at most one note to a complaint, and
the same text is not saved twice, also when an answer is tried again. An exact part
always has whole words. The texts are not in the record of the tools.

### Admin Agent

-   `list_pending_approvals`
-   `get_complaint_details`
-   `get_investigation_results`
-   `get_technician_recommendations`
-   `get_technician_availability`
-   `list_complaints`, `list_unassigned_complaints`,
    `list_overdue_complaints`, `list_blocked_complaints`, `list_active_work_orders`,
    `list_technicians`, `get_complaint_statistics`,
    `get_operational_summary`, `list_customer_equipment`
-   `record_review_decision` (permission- and confirmation-gated)
-   `record_assignment_decision` (permission- and confirmation-gated)
-   `release_technician`, `change_complaint` (permission- and confirmation-gated)

The tools that read are built (Phase 8, Part A; ADR 0012). They call the use cases of §13.1 and §25.1,
and each needs a permission: the tool does not exist for an admin without it (it is neither offered to
the model nor run).

| Tool | Arguments | Result |
|---|---|---|
| `get_operational_summary` | none | Decisions that wait by type, open complaints by status, safety risks |
| `list_pending_approvals` | `type` | At most 10, safety risks first, then the oldest; attempt and manual selection |
| `get_complaint_statistics` | `days` (1 to 90, 7) | Open by status, priority, severity; reported, completed, cancelled, rejected in the days |
| `list_complaints` | `status`, `priority`, `severity`, `search`, `longest_waiting_first` | At most 10, and whether there are more |
| `list_unassigned_complaints` | none | Approved, nobody has the job; the longest waiting first |
| `list_overdue_complaints` | `hours` (1 to 720, 48), `status` | Open and unchanged in their status for longer |
| `list_blocked_complaints` | `hours` (1 to 720, 48) | Nobody eligible, workflow failed or stalled, the technician cannot go on (with their words), or no answer of the customer for `hours`; with the reason |
| `list_active_work_orders` | `technician_id`, `status` | Jobs that a technician has |
| `list_technicians` | `search` | Name, `technician_id`, skills, regions, open jobs |
| `get_technician_availability` | `search` | Working now, time off, next free time, open jobs |
| `get_complaint_details` | `reference` | The admin's view: problem, account, equipment, job and technician, notes, questions, decisions that wait, the last 5 changes |
| `get_investigation_results` | `reference` | Of the open work order, or of the last finished one |
| `get_technician_recommendations` | `reference` | The best 5 with their reasons, why others cannot, the review's attempt |
| `list_customer_equipment` | `reference`, `search` | The equipment in use of the complaint's customer, with its `asset_id` (Part C) |

A `status` can also be written in words ("Pending assignment approval"). `reference` can be left out in a
chat about one complaint. Times are in UTC with hours, because admins ask about hours. The results have
names of customer accounts and of technicians, never email addresses, phone numbers, or site addresses. A
status comes with the words of the admin's screens and its code.

The tools that prepare a card are built (Parts B and C; ADR 0012). They decide and change nothing: each
puts a card into the chat (§8.5), and the admin decides with its button.

| Tool | Arguments | What it needs |
|---|---|---|
| `record_review_decision` | `reference`, `review`, `decision`, `comment` | A complaint review (also a reopen review), a report review, or a request to cancel that waits, a decision that it allows now, and the permission of that decision |
| `record_assignment_decision` | `reference`, `decision`, `technician_id`, `comment` | An assignment review that waits. `approve` needs a `technician_id` whom the rules allow now; `reject` ("none of these") needs a `comment` and is not possible after 3 rejections |
| `release_technician` | `reference`, `reason` | A technician who has the job, and a status that allows the release (§12.2b) |
| `change_complaint` | `reference`, `priority`, `severity`, `asset_id` | An open complaint and at least one value that is new. The equipment only before a work order exists |

`decision` is `approve`, `reject`, or `request_changes` (also in words); a report can be approved or sent
back, and a request to cancel approved or rejected. `review` (`complaint_review`, `report_review`,
`cancellation_request`, also "report" or "reopen") can be left out when only one review waits. `comment` is
required to reject and to request changes; it is in the admin's words and shown whole on the card, and it
is not in the record of the tools. `reference` can be left out in a chat about one complaint, and there only
this complaint can be decided or changed.

A technician is named by the `technician_id` of a tool result, never by a name, and equipment by its
`asset_id`. One of another organization is `NOT_FOUND`, or not valid. A technician who cannot take the job
gets no card: the tool answers `TECHNICIAN_NOT_ELIGIBLE` with the reasons in words. `reason` is required, in
the admin's words, and not in the record of the tools. Giving a job to another technician is two steps: the
release, and then the assignment review that follows from it.

### Technician Agent

-   `get_my_work_orders`, `get_my_schedule`
-   `get_work_order_details`
-   `search_technical_knowledge`
-   `record_technician_observation` (observation types include
    measurements)
-   `record_parts_used`
-   `report_blocker`
-   `attach_evidence`
-   `get_open_information_requests`
-   `submit_requested_information`
-   `submit_completion_details`

The tools that read are built (Phase 9, Part A; ADR 0013). They find only the technician's own jobs, and a job is
named by its reference. Anything else is `NOT_FOUND`. Names of customers, contact details and the address of the
site are not in the results.

| Tool | Arguments | Result |
|---|---|---|
| `get_my_work_orders` | `which`: `open`, `not_started`, `finished` | At most 10 jobs, the newest first, with the next step of each |
| `get_my_schedule` | none | Work hours of the next 7 days, time off, and open jobs with a planned time, on the technician's own clock |
| `get_work_order_details` | `job` (left out in a chat about a job) | The problem, equipment, instructions, updates, reports, files by name, open questions, the investigation if it has findings, why the technician cannot go on, what the report still needs, and the next step |
| `get_open_information_requests` | none | Questions to the technician, with their jobs |
| `search_technical_knowledge` | below, and `job` in a general chat | Below |

Two tools write (Part B; rules `technician-2`). They save at once, without a card:

| Tool | Arguments | Saves |
|---|---|---|
| `record_technician_observation` | `kind` (`observation`, `measurement`, `work_performed`, `note`), `text`, `value`, `unit`, `job` | One thing that the technician saw, measured or did |
| `record_parts_used` | `text` (one part on each line), `job` | Each part as an entry of its own |

`text` must be an exact part of a message that the technician wrote in this conversation; otherwise nothing is saved
(`VALIDATION_FAILED`). For a measurement, the number must be directly before its unit in this text, and it is saved as
written. In a conversation about a job, only this job can be written to. In a general one `job` is required,
unless only one job is under way. A message that names another job is refused. The work must be under way
(`WORK_ORDER_STATE_CONFLICT`). The same words of a message are saved once. The texts are not in the record of the
tools. The result says what was saved, on which job, and what the report still needs.

Four tools prepare a card (Part C; rules `technician-3`). They send nothing; the technician's click does (§8.5):

| Tool | Arguments | Card |
|---|---|---|
| `report_blocker` | `reason` (§12.3a), `text`, `job` | `report_blocker`. Refused with `ALREADY_BLOCKED` while one is open |
| `attach_evidence` | `job` | `add_files`. No argument names a file |
| `submit_requested_information` | as below | `answer_question`, with only what was asked. Only while a question about the report waits |
| `submit_completion_details` | `fixed`, `fixed_words`, `why_not_fixed`, `work_done`, `seen`, `parts`, `notes`, `job` | `submit_completion`, with the whole report. Not while a question waits |

All texts are exact parts of the technician's messages (`VALIDATION_FAILED` otherwise), and are not in the record of
the tools. `fixed` needs `fixed_words`: where the technician said it, after the work had started, and not as a question.
The report starts with `report_start` (§12.2) without its outcome. If something is missing, there is no card and the
result has `ask_the_technician`. The rules about the job of the conversation are those of the two tools above.

`get_my_pending_jobs`, `get_my_completed_jobs` (use `which`), `get_my_overdue_jobs` (there are no deadlines),
`get_work_order_history` and `get_equipment_history` were listed here before and are not built (ADR 0013).

### Knowledge tool contracts (agentic retrieval)

`search_technical_knowledge` (technician assistant and the investigation
agent) and `search_customer_knowledge` (customer agent) are retrieval
tools the agent calls on demand, repeatedly if needed. Mechanism:
LangChain `create_agent` (Doc 07 §10.6).

Agent-supplied arguments:

-   `query` (string, length-bounded)
-   `doc_type` (optional; the kind of document; allowlist: `manual`,
    `parts`). Not in the customer tool
-   `limit` (optional, max 5)

The customer tool searches only documents whose audience is `customer`. Any
other argument, including an organization, an audience or a filter, is refused.

Injected by the backend, never agent-controlled: organization, access
scope, actor, linked complaint/work order, equipment model/family,
workflow stage, and language.

Result: up to `limit` evidence items, each with an `evidence_id` (random, and
valid only in this answer), `title`, `version`, `pages`, `section`,
`equipment`, `applies` (`this_equipment`, `other_equipment`,
`all_equipment`; missing without a known model), `excerpt`, and the flags
`excerpt_is_cut` and `some_signs_could_not_be_read`. No whole documents,
embeddings, or internal traces. An empty result is explicit:

``` json
{ "complete": true, "results": [], "note": "no relevant approved knowledge found" }
```

`complete` is false when not everything could be searched (§14). Then nobody
may say that no document has an answer.

The result may also carry `identifiers_not_found`: error codes, part numbers,
or model names from the query that are in no document the caller may see. It
does not reveal whether another organization has them.

Implementation: a LangChain `@tool(response_format="content_and_artifact")`
wrapper over the retrieval service for the investigation agent, and an
`AgentTool` like all others for the agents of the chat. All call the port
`KnowledgeRetrieval`. Search caps are configuration of the
prebuilt `ToolCallLimitMiddleware` (`tool_name`, `run_limit`) plus an
overall `ModelCallLimitMiddleware`, not custom code.

Default caps per run: investigation 5 searches, technician turn 5,
customer turn 2, plus tool-time and evidence-size caps. When a cap is hit
the tool returns a limit message, and the agent must answer with what it
has or state that the evidence is insufficient.

**Sources of an answer.** The model writes the `evidence_id` in square brackets
behind what it has taken from an excerpt. The backend takes every such mark out
before anything is saved or sent, and ignores one that no search of this answer
has returned. What was named becomes the event `sources` (§9) and the field
`sources` of the message (`GET /conversations/{id}/messages`):

| Field | Meaning |
|---|---|
| `title`, `version`, `page_start`, `page_end` | As they were when the answer was written |
| `state` | As it is now: `current`, `replaced` (a newer version was published), `withdrawn` |
| `document_id`, `version_id` | What can be opened (§14): of a replaced version the newer one. `null` when it was withdrawn, and always for customers |

`sources` is `null` when no document was found, and empty when some were found
and the answer names none. The findings of an investigation (§12, §13) have the
same `sources` in place of `evidence_ids`.

### Information request tool contracts

`get_open_information_requests` (read) lists the actor's open requests.
For a customer, `submit_requested_information` takes the arguments above, and the
answer is sent with the button of the card. For a technician (Phase 9) it takes
`request_id`, `answers` (object keyed by field key), and optional `evidence_ids`.
Actor and organization come from the trusted context. The backend authorizes the actor as the
addressee, validates against the field specs, applies idempotency, and
returns `accepted`, `missing_fields`, or `invalid`. The agent cannot close
or cancel a request or resume the workflow.

Tool contracts should specify: - typed input schema - trusted context
dependencies - authorization policy - idempotency behavior - application
service invoked - typed result - expected errors - side-effect
classification - confirmation policy - audit behavior

Tool names and payloads are illustrative until tool contract
implementation.

## 16. Complaint creation tool contract

Primary intake uses the agent tool; the fallback REST endpoint (§10.4) shares the same use case.

Illustrative input:

``` json
{
  "asset_id": "asset_01",
  "description": "Water is leaking from the AC.",
  "symptoms": {
    "location": "room 204",
    "when_observed": "today"
  }
}
```

Trusted execution context supplies: - authenticated customer actor -
organization and account scope - conversation ID -
request/correlation ID - operation idempotency identity

The tool/application use case: 1. Validates customer scope and asset
ownership/access. 2. Validates required complaint information. 3.
Applies domain rules. 4. Creates complaint. 5. Writes audit and outbox
event in the transaction. 6. Returns confirmed complaint ID, display
reference, and status.

Illustrative result:

``` json
{
  "success": true,
  "complaint_id": "cmp_01",
  "display_reference": "FO-1042",
  "status": "pending_admin_review"
}
```

The agent may tell the customer it was registered only after receiving
this confirmed result.

The input may also carry `confirm_not_duplicate` and
`follow_up_of_complaint_id`. When the use case finds possible duplicates it
creates nothing and returns `{ "success": false, "result":
"possible_duplicate", "candidates": [...] }` (§27.3). The agent then asks
the customer what they want instead of retrying on its own.

## 17. Workflow APIs: what we expose and what we do not

Clients should query business status and submit authorized business
events. They should not manipulate LangGraph directly.

Expose: - complaint status and timeline - review status and decisions -
assignment status - work-order status - completion/report status -
permitted actions derived from authorization and current state

Do not expose public endpoints such as: - `POST /langgraph/resume` -
`POST /celery/tasks` - `GET /graph/checkpoint` -
`POST /workflow/node/{node_name}`

Internal dispatch uses persisted outbox events, Celery, and graph
checkpointing. If an internal operations/recovery API is needed, it is
privileged, separately secured, and audited.

## 18. Pagination and filtering

Use consistent cursor-based pagination for potentially large
collections:

``` http
GET /api/v1/complaints?limit=25&cursor=<opaque-cursor>
```

Response:

``` json
{
  "items": [],
  "next_cursor": null
}
```

Filtering and sorting must be allowlisted and authorization-scoped. Do
not accept arbitrary SQL field names or unrestricted query expressions.

## 19. Concurrency and idempotency

For consequential mutations: - Require idempotency keys. - Persist
operation key and outcome. - Use database uniqueness constraints where
appropriate. - Use optimistic concurrency via expected version where
review decisions can race. - Return the existing operation result for
safe duplicate requests. - Return `409` for conflicting state/version
changes. - Reconcile ambiguous external outcomes before retrying.

Idempotency should be scoped to actor/operation as defined by the
application and retained for an appropriate period. Exact
storage/retention policy belongs in implementation.

## 20. API security and privacy

-   Verify Clerk token at API boundary.
-   Resolve internal actor and permissions.
-   Check entity-level access on every request.
-   Validate conversation purpose and linked complaint/work order.
-   Use role-scoped response DTOs.
-   Avoid mass assignment: clients cannot set protected status, owner,
    reviewer, or assignment fields arbitrarily.
-   Rate-limit chat, tool-triggered operations, file uploads, and
    sensitive endpoints.
-   Validate file content, size, MIME/type, and storage access.
-   Redact sensitive fields in logs.
-   Use request IDs and audit records for sensitive actions.
-   Prevent cross-role conversation leakage.
-   Treat agent-generated arguments and retrieved content as untrusted.

## 21. OpenAPI and contract validation

FastAPI should generate OpenAPI from explicit request/response models.

Recommended implementation practices: - Pydantic request/response
schemas. - Explicit DTOs instead of returning ORM models. - Stable enums
and documented transitions. - Schema examples. - Contract tests for
response/error schemas. - Generated frontend types where practical. -
Versioned SSE event schemas. - Tests for role-based response
visibility. - Tests that reject client-supplied trusted identity/role. -
Tests for idempotency, stale version, and duplicate requests.

## 22. Frontend API client boundaries

The React web app should use a typed API client that centralizes: - Clerk token
acquisition/injection. - Request IDs. - Error normalization. - Retry
policy for safe requests. - Idempotency keys for mutations. -
Pagination. - SSE parsing and reconnection. - Upload flow. - Response
schema validation where practical.

UI components should not call internal agent tools directly. They call
public API endpoints or streaming chat endpoints. Agent tools are
invoked server-side.

## 23. Suggested router/module organization

The canonical module layout is Document 02 §2.9: route groups live under
`app/api/v1/<group>/` (`conversations`, `complaints`, `reviews`,
`assignments`, `work_orders`, `technician`, `admin`, `knowledge`,
`uploads`, `me`). Each group keeps its own `routes.py` and `schemas.py`;
`router.py` and shared dependencies (`auth`, `request_context`) sit in
`app/api/`.

Routers handle HTTP concerns and delegate to application use cases/query
services. Tool adapters can call those same application services without
pretending they are HTTP clients.

## 24. Contract decisions and open questions

Established: - Versioned FastAPI REST API. - Clerk authentication;
backend authorization. - Chat-first complaint intake. - SSE is the
chat streaming transport. - Separate conversations for
customer/admin/technician purposes. - Agent tools are internal contracts
and share application use cases with public APIs. - Decisions and
technician updates persist before workflow resumption. - Workflow is not
controlled by public graph endpoints. - PostgreSQL business state is
authoritative. - Idempotency and concurrency controls for mutations.

Still to finalize: - Exact endpoint inventory based on frontend screens
and use cases. - Conversation lifecycle (chats go by their age, Doc 03 §12; nobody can delete one by hand). - Upload provider and direct-upload mechanism. -
Confirmation UX. - DTOs and exact pagination
strategy. - Internal tool schemas
and error mapping. - API versioning policy for future breaking changes.

## 25. Operational query contracts

These are the read endpoints behind the general Admin and Technician conversations and the matching screens. The conversational agent's tools call the same application query services (§15). Final endpoint shapes can be consolidated based on frontend needs.

### 25.1 Admin queries

-   Pending approvals: `GET /api/v1/reviews/pending` (§11.1). There is no separate `/admin/approvals` endpoint.
-   `GET /api/v1/admin/complaints?status=...&priority=...&severity=...&overdue_hours=...&q=...&sort=newest|longest_waiting`
-   `GET /api/v1/admin/complaints/statistics?days=7`
-   `GET /api/v1/admin/complaints/unassigned` (the longest waiting first)
-   `GET /api/v1/admin/complaints/overdue?hours=48&status=...` (open, unchanged in their status for longer)
-   `GET /api/v1/admin/complaints/blocked?hours=48&limit=...` (each with `why`: `nobody_eligible`, `workflow_failed`, `workflow_stalled`, `technician_blocked`, `waiting_for_customer`, and `since`; `complaint.blocker` has the reason and the technician's words)
-   `GET /api/v1/admin/work-orders?status=...&technician_id=...` (jobs that a technician has)
-   Technicians and their availability: §26.3.
-   `GET /api/v1/admin/operations/summary` (from Phase 4): `pending_reviews` by type, `complaints` by status (also with 0), `open_complaints`, and `open_safety_risks`.

Built in Phase 8, Part A (ADR 0012), without screens: the Admin Agent's tools and these endpoints call the
same use cases. The lists of complaints carry the open work order's reference and its technician, and
`status_changed_at`. There are no deadlines in the app, so "overdue" means: open, and in the same status
for more than the given hours. `hours` is 1 to 720, `days` 1 to 90.

All of them require admin authorization and organization scoping. Filters are validated, pagination is bounded, and DTOs are minimized. Counts and summaries are computed from authoritative persisted records, never from agent memory or conversation history.

### 25.2 Technician queries

-   Assigned work: `GET /api/v1/work-orders/assigned` (§12.1); `status=finished` has the completed jobs.
-   `GET /api/v1/technician/schedule` (from Phase 9): `time_zone`, `work_hours`, `time_off` that has not ended (without its kind and note), `at_work_now`, `next_at_work`, `open_jobs`, and `planned_jobs`. Needs `work_order:read_assigned`.

There are no endpoints for overdue jobs, because there are no deadlines, and none for the history of a job (ADR 0013).

The backend derives the technician's identity from the trusted auth context. No technician ID query parameter can widen access, and each work-order detail or history endpoint performs resource-level authorization.

### 25.3 Agent tools and query behavior

The internal tool registry exposes role-appropriate names such as `list_pending_approvals`, `get_complaint_statistics`, `list_unassigned_complaints`, `get_my_work_orders`, and `get_my_schedule`. Tool inputs use validated filters, bounded page sizes, and explicit sorting. Tools return typed, minimized records, plus pagination and count metadata where relevant.

Operational read tools never create or resume a complaint lifecycle workflow. Mutation tools call application use cases, enforce authorization, idempotency, concurrency, and the confirmation policy, and emit persisted domain and outbox events when workflow progression is required.

### 25.4 Conversation and workflow identifiers

A general conversation has a conversation ID and may have an agent checkpoint thread ID. It does not need a complaint lifecycle `workflow_id`. If a conversation discusses several complaints or work orders, those references are query results or explicit context, not automatic conversation links. Linking a conversation to a specific entity is an explicit, authorization-checked backend operation.

These contracts do not expose LangGraph checkpoints, Celery task IDs, or tool registry controls as public API.

## 26. Setup data, invitation, and import APIs

These endpoints let admins put the data that technician ranking depends on into the system: skills, regions, asset types, technicians, customers, assets. They also cover invitations, CSV import, and a readiness check. The data model is Doc 03 §4.17, the use cases are Doc 02 §2.29, and the screens are Doc 10 §6.4.

### 26.1 Conventions

- Paths are under `/api/v1/admin/...`. Reads need `setup:read`, writes need `setup:manage`, and invitations and administrators need `user:manage` (Doc 04 §6).
- The organization comes from the trusted context. A client never sends it, and an `organization_id` field in a body or a CSV is rejected with `400`.
- Every `POST` that creates something requires `Idempotency-Key`. Every `PATCH` and `PUT` carries `expected_version`; a stale version returns `409`.
- There are no hard deletes. Use `active` or `status` changes.
- A catalog `code` is 2 to 40 letters, digits, `_` or `-`, unique within the organization, and fixed after creation, because CSV files match on it.
- Lists use the cursor pagination and allowlisted filters of §18. They have a fixed order, and `q` finds a part of a name or a reference.
- In a `PATCH`, a field that is not sent stays as it is, and `null` clears it where that is possible. An optional `reason` is saved beside the audit entry when the `status` changes (Doc 03 §12).
- Every change of §26.2 to §26.4 gives the same answer: `id`, `version`, `change` (`created`, `updated`, `unchanged`), and `warnings` (`duplicate_serial_number`, `person_details_kept`: the name and phone of a person who has signed in are their own). Adding time off returns only the `id`, and cancelling it returns `204`.
- New error codes (the envelope is §7):

| Code | HTTP | Meaning |
|---|---|---|
| `ACCOUNT_NOT_PROVISIONED` | 403 | Signed in with Clerk, but no invitation matches (Doc 04 §5). Can be returned by any endpoint on the first request. |
| `ACCOUNT_DISABLED` | 403 | The person is switched off in FieldOps. Can be returned by any endpoint. |
| `ORGANIZATION_ACCESS_DENIED` | 403 | No active membership, or `X-Organization-Id` is not one of the person's organizations. The answer does not say which. |
| `ORGANIZATION_REQUIRED` | 400 | The person has several organizations and sent no `X-Organization-Id`. |
| `LAST_ACTIVE_ADMIN` | 409 | The change would leave the organization without an active admin. |
| `CODE_IN_USE` | 409 | The `code`, `employee_ref`, `account_ref`, or asset reference already exists. |
| `TECHNICIAN_HAS_OPEN_ASSIGNMENTS` | 409 | Deactivation refused. `details.work_orders` lists their references. |
| `IMPORT_FILE_INVALID` | 422 | The file as a whole cannot be used. `details.reason`: `encoding`, `delimiter`, `header`, `format`, `too_many_rows`, or `empty`. |
| `DUPLICATE_DOCUMENT` | 409 | The same file is in the knowledge base of this organization already. `details.document_id` names the document (§14.1). |
| `WARNINGS_NOT_ACCEPTED` | 409 | Not all of the text of a document was read well, and the admin has not confirmed it. `details.warnings`: `pages_not_read`, `many_pages_without_text`, `unreadable_signs` (§14.1). |
| `IMPORT_NOT_VALIDATED` | 409 | Commit requested before validation finished, after it expired or was cancelled, or when no row would change anything. `details.current_status` says which. |
| `IMPORT_IN_PROGRESS` | 409 | Another commit of the same type is running. |
| `INVITATION_NOT_OPEN` | 409 | The invitation is in a state in which it cannot be resent or revoked (§26.5). `details.current_status` says which. |
| `RATE_LIMITED` | 429 | Too many of these in one hour. `details.remaining` says how many are still possible now, and `details.retry_after_seconds` when to try again (§7). |

### 26.2 Catalogs

- `GET /admin/skills`, `POST /admin/skills`, `PATCH /admin/skills/{skill_id}` (name, description, `active`).
- `GET /admin/regions`, `POST /admin/regions`, `PATCH /admin/regions/{region_id}`.
- `GET /admin/asset-types`, `POST /admin/asset-types`, `PATCH /admin/asset-types/{asset_type_id}`.
- `PUT /admin/asset-types/{asset_type_id}/skills` replaces the list of skills the type needs:

``` json
{
  "skills": [
    { "skill_id": "skill_01", "requirement": "required" },
    { "skill_id": "skill_02", "requirement": "preferred" }
  ],
  "expected_version": 3
}
```

The lists have an `active` filter. An asset type in the list includes its skills.

### 26.3 Technicians

- `GET /admin/technicians`. Filters: `status`, `skill`, `region`, `invitation_status`, `warning`, `q`. Each item has status, skill and region counts, invitation status, and `warnings` (`no_skills`, `no_work_hours`, `no_regions` if the organization uses regions, and `skill_expiring` for a skill that has expired or expires within 30 days).
- `invitation_status` is `not_invited`, or the state of the latest invitation: `pending_send`, `sent`, `accepted`, `expired`, `revoked`, `failed`. It is `accepted` for everybody who is active.
- `POST /admin/technicians` creates the technician and an `invited` user. No email is sent.
- `GET /admin/technicians/{technician_id}` adds the skills, regions, work hours, `effective_time_zone`, `open_work_orders`, and `can_edit_person`. `PATCH` changes the profile fields and `status`, but never the email. Deactivating while the technician has open assignments returns `TECHNICIAN_HAS_OPEN_ASSIGNMENTS`.
- `PUT /admin/technicians/{technician_id}/skills`: `{ "skills": [{ "skill_id", "proficiency", "valid_until" }], "expected_version" }`.
- `PUT /admin/technicians/{technician_id}/regions`: `{ "regions": [{ "region_id" }], "expected_version" }`.
- `PUT /admin/technicians/{technician_id}/work-hours`: `{ "work_hours": [{ "weekday", "start_time", "end_time" }], "expected_version" }`.
- `GET`, `POST` `/admin/technicians/{technician_id}/time-off` and `DELETE /admin/technicians/{technician_id}/time-off/{time_off_id}`. `DELETE` cancels the entry and keeps the row. The list shows the latest first, gives the technician's `time_zone`, and each entry says whether it `can_cancel`.
- `GET /admin/technicians/availability` is derived from work hours, time off, and workload. Each item has `on_shift_now`, `time_off_now`, `next_available_start`, `open_jobs`, and `max_active_jobs`.
- Self-service for technicians (`availability:update_own`): `GET`, `POST /technician/time-off` and `DELETE /technician/time-off/{time_off_id}`. The backend checks that the profile is the caller's own.

### 26.4 Customers, contacts, assets

- `GET /admin/customers`, `POST /admin/customers`, `GET /admin/customers/{customer_id}`, `PATCH` (name, contact details, address, `status`). The list has the filters `status`, `missing` (`no_contacts`, `no_assets`), and `q`.
- `GET /admin/customers/{customer_id}/contacts` and `POST` (name, email, phone). `POST` creates an `invited` user and the account membership. `PATCH /admin/customers/{customer_id}/contacts/{user_id}` changes the contact's status. It needs a `reason`, and it is refused until the person has accepted the invitation (`can_change_status`).
- `GET /admin/assets` (filters: `customer_id`, `asset_type_id`, `region_id`, `status`, `q`), `POST /admin/assets`, `GET /admin/assets/{asset_id}`, `PATCH` (including `status: retired`, and back to `active`). An asset stays with its customer.

### 26.5 Invitations

- `GET /admin/invitations` (`setup:read`). Filters: `status` (may be given several times), `role`, `q`. It lists everybody who was added, also before the first invitation, and without those who are switched off. A contact person of two customers appears twice. Each item has the person, `role`, `technician_id`, `customer_account_id` and `customer_name`, `status` (as in §26.3), `invitation_id`, `sent_at`, `expires_at`, `problem` (`address_refused`, `service_unavailable`, `unclear`, `refused`; only for a failed one; `unclear` comes after a restore, when nobody knows whether it was sent, ADR 0016), and `allowed_actions` (`invite`, `resend`, `revoke`; empty without `user:manage`). The same object is `invitation` in the details of a technician and in the list of contacts.
- `POST /admin/invitations` invites people who were already added:

``` json
{ "user_ids": ["usr_01", "usr_02"] }
```

The response is `202` and gives one outcome per user in `results`: `queued`, `already_pending`, `already_active`, or `switched_off`. One request may carry up to 200 users. An unknown user or too many invitations stop the whole request. The limit is 500 per hour and organization, and counts invitations and resends. Somebody who is a contact of several customers gets an invitation for each.

- `POST /admin/invitations/{invitation_id}/resend` (`202`) and `POST /admin/invitations/{invitation_id}/revoke` (`200`). Both return the `invitation_id`, need an `Idempotency-Key`, and have no body. Resend is for `sent`, `expired`, and `failed`. Revoke is for `pending_send` and `sent`. After a revoke, the person is invited again with `POST /admin/invitations`.
- Not built yet: `POST /admin/administrators` (`user:manage`) adds another admin as an `invited` user with an admin membership. They are then invited like everyone else.

### 26.6 CSV import

The steps are: get a template, upload, wait for validation, review the preview, confirm, and read the result.

- `GET /admin/imports/templates/{type}` returns a CSV template (header row plus one example row). `type` is `skills`, `regions`, `asset_types`, `technicians`, `customers`, `contacts`, or `assets`.
- `POST /admin/imports` (multipart: `type`, `file`; `Idempotency-Key` required) stores the file and starts validation. It returns `201` with `import_id`. Any other form field is refused with `400`. A file that is too large returns `413`, a file that is not CSV `415`, and a bad file `IMPORT_FILE_INVALID`. At most 20 per hour and organization (`RATE_LIMITED`).
- `GET /admin/imports?type=` lists the imports, the newest first (cursor pagination).
- `GET /admin/imports/{import_id}` returns the type, status, counts (total, create, update, unchanged, warning, error, applied), `problem`, who uploaded it, `expires_at`, `has_rows`, `allowed_actions` (`commit`, `cancel`, `download_errors`), and `version`. The screen asks again while the status is `uploaded`, `validating`, or `committing`. There is no `operation_id` (ADR 0008).
- `GET /admin/imports/{import_id}/rows?action=error` lists the rows in the order of the file (row number as a spreadsheet shows it, key, action, applied, warnings, errors). Other filters: `create`, `update`, `unchanged`.
- `GET /admin/imports/{import_id}/errors.csv` returns the rows with errors plus `error_code` and `error_message` columns, so the admin can fix them and upload only those. Both columns are accepted in an upload and ignored. Any cell starting with `=`, `+`, `-`, `@`, tab, or carriage return is prefixed with `'` (Doc 11 §9.3), and an upload takes this `'` away again.
- `POST /admin/imports/{import_id}/commit` (`Idempotency-Key`, `expected_version`) confirms what the admin saw. It returns `202`.
- `POST /admin/imports/{import_id}/cancel` (`Idempotency-Key`) works before the commit starts.

Reading needs `setup:read`, and everything else `setup:manage`.

**File rules.** UTF-8, comma-separated, one header row, up to 5,000 rows and 5 MB. The required columns must be there, the others can be left out, the order does not matter, and an unknown column (also `organization_id`) refuses the file. The example row of the template is a row error, so nobody imports it by accident. A column that is present with a value replaces that field (for list columns, the whole list). A blank cell leaves the field unchanged. Clearing a value is done on the screens. Rows with errors are skipped and reported; the valid rows still apply. A re-upload of the same file changes nothing, because rows match on their natural key.

**Load in this order**, because later files point to earlier ones by code:

| Order | `type` | Columns (required in bold) | Natural key |
|---|---|---|---|
| 1 | `skills` | **`code`**, **`name`**, `description`, `active` | `code` |
| 1 | `regions` | **`code`**, **`name`**, `active` | `code` |
| 2 | `asset_types` | **`code`**, **`name`**, `required_skills`, `preferred_skills`, `active` | `code` |
| 3 | `technicians` | **`employee_ref`**, **`name`**, **`email`**, `phone`, `time_zone`, `max_active_jobs`, `regions`, `skills`, `work_days`, `work_start`, `work_end`, `status` | `employee_ref` |
| 4 | `customers` | **`account_ref`**, **`name`**, `email`, `phone`, `address`, `status` | `account_ref` |
| 5 | `contacts` | **`account_ref`**, **`name`**, **`email`**, `phone` | `email` in the account |
| 6 | `assets` | **`asset_ref`**, **`account_ref`**, **`asset_type`**, `manufacturer`, `model`, `serial_number`, `region`, `site_address`, `install_date`, `status` | `asset_ref` |

Multi-value columns use `;` between items. `skills` uses `CODE:proficiency` with an optional expiry date, for example `HVAC:expert;ELEC:qualified:2027-06-30`. `work_days` is `MON;TUE;WED;THU;FRI`, and `work_start` and `work_end` apply to each of those days (split shifts and time off are entered on the screens). An unknown code in any column is a row error; imports never create catalog entries by accident. Imports never send invitations.

### 26.7 Setup status

``` http
GET /api/v1/admin/setup/status
```

Needs `setup:read`. Returns counts for each area, `ready_for_assignments` (true when at least one technician who has signed in fits at least one asset type that needs a skill, by skills, region if the organization uses regions, and work hours; time off and workload do not count), and a list of `issues`. Each issue has a `code`, a `severity` (`warning` or `blocker`), a `count`, a short `hint`, and the `screen` where it can be fixed (`skills`, `asset_types`, `technicians`, `customers`, `invitations`, `emails`). Issue codes: `NO_SKILLS_DEFINED`, `NO_ASSET_TYPES`, `NO_TECHNICIANS`, `NO_TECHNICIAN_READY`, `TECHNICIAN_NO_SKILLS`, `TECHNICIAN_NO_WORK_HOURS`, `TECHNICIAN_NO_REGIONS`, `TECHNICIAN_SKILL_EXPIRING`, `ASSET_TYPE_NO_SKILLS`, `CUSTOMER_NO_CONTACTS`, `CUSTOMER_NO_ASSETS`, `INVITES_NOT_SENT`, `INVITATION_FAILED`, `INVITATION_EXPIRED`, `EMAIL_FAILED`, `NO_DEFAULT_CAPACITY`. It is computed from stored records and never blocks any action.

### 26.8 Customer asset list

``` http
GET /api/v1/me/assets
```

Customers only. Returns the active assets of the caller's customer accounts (ID, type, manufacturer, model, serial number, reference, site address, location, and the customer account), ordered by type, with an optional `q` filter and the usual `cursor` and `limit`. Needs `complaint:create`. The `get_customer_assets` tool (§15) and the structured complaint form's asset picker use the same query service.

### 26.9 Work-order required skills

- `GET /api/v1/work-orders/{work_order_id}/required-skills` (admin).
- `PUT /api/v1/work-orders/{work_order_id}/required-skills` (`assignment:propose`, `expected_version`) replaces the list of `{ "skill_id", "requirement" }`. The version is the work order's.

Allowed until the assignment is approved; after that it returns `409`. The change is audited. The assignment review (§11.2) shows the new result the next time it is read. To get a fresh AI recommendation (Phase 7), the admin chooses "needs revision" in the assignment decision (§13.2; Doc 06 §5.3).

### 26.10 Staff members and roles

Both need `user:manage`.

- `GET /admin/members` lists the staff of the organization: `id`, `user_id`, `display_name`, `email`, `role`, `status`, `version`.
- `PATCH /admin/members/{member_id}` changes `role` (`admin`, `technician`) or `status` (`active`, `inactive`). The body needs `expected_version` and a `reason`, which is saved in the audit log.
- Refused with `409`: an old version (`STALE_VERSION`), the last active admin (`LAST_ACTIVE_ADMIN`), a technician with open assignments (`TECHNICIAN_HAS_OPEN_ASSIGNMENTS`), and a member who has not accepted the invitation (`INVALID_STATE_TRANSITION`).
- A change applies to the person's next request. It affects only this organization (Doc 04 §12).

## 27. Closing the loop: confirm, reopen, cancel, duplicates

Data model: Doc 03 §4.18. Use cases: Doc 02 §2.30. Screens: Doc 10 §6.5.

Built in Phase 3: all use cases, the decision on a cancellation request (§11.3), the answer to "Is it fixed?" (§10.5), and the new fields of the details. Built in Phase 4: the endpoints of §27.2, §27.4 to §27.6 and the admin cancel of §27.7 (ADR 0006, decision 29; ADR 0007).

### 27.1 Conventions

- Customer endpoints are under `/api/v1/complaints/{complaint_id}/...`. The account scope comes from verified membership, never from the request.
- Every `POST` requires `Idempotency-Key`. Endpoints that change state carry `expected_version` (the complaint's version); a stale version returns `409`.
- New error codes (the envelope is §7):

| Code | HTTP | Meaning |
|---|---|---|
| `POSSIBLE_DUPLICATE` | 409 | A similar complaint exists. Nothing was created. `details.candidates` lists them (§27.2). |
| `REOPEN_WINDOW_CLOSED` | 409 | The reopen window has ended. `details` has `completed_at`, `window_days`, and `hint: "follow_up"`. |
| `CANCELLATION_ALREADY_REQUESTED` | 409 | The customer has already asked to cancel, and an admin has not decided yet. |

- Other state problems use the existing `COMPLAINT_STATE_CONFLICT`, with `details.current_status`. The app loads the complaint again to get the new `allowed_actions`.
- Complaint details (§10.2) gain these fields: `allowed_actions`, `completed_at`, `closed_by`, `confirmation_due_at`, `reopen_deadline`, `reopen_count`, and `related` (`follow_up_of`, `duplicate_of`, `follow_ups`). `allowed_actions` is a list drawn from `add_note`, `cancel`, `ask_to_cancel`, `confirm_resolution`, `reopen`, and `report_again` for customers, and `update`, `cancel_as_admin`, and `mark_duplicate` for admins. A person who is both gets both sets. `report_again` means that a completed complaint cannot be reopened any more, but a new one can follow it up. The backend computes it from the status, the role, and the window. The app uses it and never guesses.

### 27.2 Similar complaints

``` http
GET /api/v1/complaints/similar?asset_id=asset_01
```

Needs `complaint:create`. Returns the possible duplicates by the rule in Doc 03 §4.18: for each, the ID, display reference, status, created time, a short description, the match reason (`open_same_asset`, `awaiting_confirmation_same_asset`, or `recently_completed_same_asset`), and the allowed actions (`add_note`, `reopen`, or `report_again`). Without an `asset_id` the list is empty. The `check_similar_complaints` tool uses the same query service.

### 27.3 Creating a complaint (changes to §10.4 and §16)

The form endpoint accepts two more fields:

``` json
{
  "asset_id": "asset_01",
  "description": "Water is leaking from the AC again.",
  "confirm_not_duplicate": false,
  "follow_up_of_complaint_id": null
}
```

- If candidates exist and `confirm_not_duplicate` is false, nothing is created. The endpoint returns `409 POSSIBLE_DUPLICATE`.
- After the customer says it is a different problem, the client retries with `confirm_not_duplicate: true` and a new `Idempotency-Key`.
- `follow_up_of_complaint_id` must name a completed complaint of the same account. The new complaint is linked to it (`follow_up`), and the admin sees the link. It is never a candidate itself, so a follow-up needs `confirm_not_duplicate` only when there is another similar complaint.
- The chat has no `confirm_not_duplicate`, and the agent cannot say it for the customer. The click names the similar complaints that the person has seen (§8.5). Those that were really similar are in the audit event, as `different_from`.

### 27.4 Add details

``` http
POST /api/v1/complaints/{complaint_id}/notes
```

Needs `complaint:update_own`. Body: `{ "body": "...", "evidence_ids": [] }`. Returns `201` with the note. `evidence_ids` names drafts of the customer for this complaint (§12.4); the same holds in §27.6. Allowed from `pending_admin_review` to `awaiting_customer_confirmation`; otherwise `COMPLAINT_STATE_CONFLICT`.

### 27.5 Cancel

``` http
POST /api/v1/complaints/{complaint_id}/cancel
```

Needs `complaint:cancel_own`. Body: `{ "reason_text": "...", "expected_version": 5 }`. The result is one of:

``` json
{ "result": "cancelled", "status": "cancelled" }
```

``` json
{ "result": "cancellation_requested", "review_id": "rev_07", "status": "in_progress" }
```

The status at commit time decides which one happens (Doc 03 §9). `ask_to_cancel` in `allowed_actions` means the second result is expected. It is missing while a request is open. A stale `expected_version` returns `409` when the complaint would be cancelled at once. When work has started in the meantime, the request to cancel is created in spite of the old version.

### 27.6 Confirm or reopen

- `POST /api/v1/complaints/{complaint_id}/resolution` (`complaint:resolve_own`). Body: `{ "outcome": "fixed" | "not_fixed", "comment": "...", "evidence_ids": [], "expected_version": 5 }`. A comment is required for `not_fixed`. Only while the status is `awaiting_customer_confirmation`. Returns `{ "status": "completed" }` or `{ "status": "pending_admin_review", "review_id": "..." }`.
- `POST /api/v1/complaints/{complaint_id}/reopen` (`complaint:resolve_own`). Body: `{ "reason": "...", "evidence_ids": [], "expected_version": 6 }`. For a completed complaint within `reopen_window_days`; otherwise `REOPEN_WINDOW_CLOSED`. Returns `{ "status": "pending_admin_review", "review_id": "..." }`.
- The chat card answers the same use case through `POST /api/v1/information-requests/{id}/responses` (§10.5) and the `submit_requested_information` tool. The card's fields are `outcome` and `comment`.

### 27.7 Admin actions and reviews

- `POST /api/v1/admin/complaints/{complaint_id}/cancel` (`complaint:cancel`). Body: `{ "reason_code": "admin_decision" | "duplicate", "reason_text": "...", "duplicate_of_complaint_id": null, "expected_version": 5 }`. For `duplicate`, the original is required, must be in the same customer account, and must not be cancelled. Allowed up to `awaiting_completion_details` (Doc 03 §4.18). `reason_text` is required for `admin_decision` and optional for `duplicate`. The answer is the same as in §27.5.
- `GET /api/v1/admin/complaints/{complaint_id}/possible-originals?q=...` (`complaint:cancel`). The complaints that this one can be a duplicate of, in the form of §10.1.
- `GET /api/v1/reviews/pending?type=...` (§11.1) accepts `complaint`, `assignment`, and `cancellation_request`. A reopen review is a `complaint` review with `kind: "reopen"`.
- The decision endpoint (§11.3) works for both new cases:
  - **Reopen review:** `approve` creates the work order and a new workflow run. `reject` needs a comment and returns the complaint to `completed`. `request_changes` asks the customer for more information (the complaint goes to `awaiting_customer_info`).
  - **Cancellation request:** `approve` cancels the complaint. `reject` needs a comment and the work continues. `request_changes` is not allowed.
- `GET /api/v1/reviews/{review_id}` for a reopen review (§11.2) includes the customer's reason and evidence, the earlier work orders with technician names, completion dates and reports, and `reopen_count`.

### 27.8 Customer Agent tools

The tool names are canonical here and in §15. The trusted context supplies the account and the actor (Doc 04 §9).

| Tool | Purpose | Confirmation |
|---|---|---|
| `check_similar_complaints` | Possible duplicates for an asset (§27.2) | No (read only) |
| `add_complaint_note` | Add details to an open complaint (§27.4) | No; idempotent, and only the customer's own words |
| `cancel_complaint` | Cancel, or ask to cancel (§27.5) | Yes |
| `reopen_complaint` | Reopen a completed complaint (§27.6) | Yes |
| `submit_requested_information` | Answer an open question, also "Is it fixed?" (§10.5) | Yes |

With "Yes", the tool only prepares the change, and the customer confirms it on a card (§8.5). So a tool never returns "cancelled" or "reopened". The agent learns from the facts of its next answers what the customer did, and only then it may say that something was done.

## 28. Notifications

What a person is told in the app (Phase 11, Part C, ADR 0015). Every role has the permission `notification:read_own`, and everybody sees only their own (Doc 04 §7). Who hears of what is in Doc 08 §14.

``` http
GET /api/v1/notifications?unread=false&cursor=&limit=25
GET /api/v1/notifications/unread
PUT /api/v1/notifications/{notification_id}/read
PUT /api/v1/notifications/read
```

**The list** has the newest first, of all roles of the person, in pages (§18):

``` json
{
  "items": [
    {
      "notification_id": "uuid",
      "type": "work_finished",
      "area": "customer",
      "complaint_id": "uuid",
      "work_order_id": null,
      "review_id": null,
      "reference": "FO-7",
      "closes_at": null,
      "created_at": "2026-12-27T09:00:00Z",
      "read_at": null
    }
  ],
  "next_cursor": null
}
```

- There is no text. The app makes it from `type`, so the backend can never put something internal into it.
- `area` is the role in which the person hears of it. An admin gets `complaint_id`, and `review_id` if something is to be decided. A technician gets only `work_order_id`, and it is `null` when the job is not theirs any more. A customer gets only `complaint_id`.
- `reference` is the one of the job for a technician, and of the complaint for the others.
- `closes_at` is only in a `confirmation_reminder`: without an answer the complaint closes then.

**The number** is `{"unread": 3}`. Marking as read answers with the new number.

**Marking as read** is a `PUT` and needs no `Idempotency-Key`: repeating it changes nothing, and the first `read_at` stays. For all, the body is `{"up_to": "uuid"}`, the newest notification that the person saw. One that came in the meantime stays unread. A notification of somebody else is `404 NOT_FOUND`.

### 28.1 The switch for emails

``` http
PUT /api/v1/me/email-notifications
```

The body and the answer are `{"enabled": false}`. Every role has it (`notification:read_own`). It is for the person, in all their roles and organizations. `GET /me` has it as `user.emails_enabled`. The list above always has everything. Invitations are not meant.

### 28.2 Failed emails

``` http
GET  /api/v1/admin/emails/failed?cursor=&limit=25
POST /api/v1/admin/emails/{email_id}/send-again
```

- **The list** (`setup:read`) has the newest first: `email_id`, `type`, `recipient_name`, `recipient_role`, `complaint_id`, `complaint_reference`, `failed_at`, and `problem`. It never has the content, the address or the key.
- `problem` is `unclear` (no clear answer, so it may have arrived), `service_unavailable`, `too_old` (it waited for days), or `refused`.
- **Send again** (`user:manage`, with an `Idempotency-Key`) answers `202` with `{"email_id": "uuid"}`. The email leaves the list and goes out afterwards, after the same checks as the first time (Doc 08 §14.4). If it fails again, it comes back. One that is not `failed` is `409 EMAIL_NOT_FAILED`.

## 29. Summary

The API layer is the stable boundary between the frontend and backend
capabilities. Chat requests enter the conversation runtime; agent tools
call application use cases; business operations persist to PostgreSQL;
outbox events dispatch lifecycle execution; and clients observe the
resulting state through authorized business APIs.

The API does not expose the AI's internal reasoning, graph checkpoint
state, or Celery execution mechanics. It exposes verified outcomes,
conversation events, business records, decisions, and permitted actions.
