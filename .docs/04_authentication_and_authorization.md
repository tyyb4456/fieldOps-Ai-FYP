# 04 --- Authentication and Authorization

## 1. Purpose and Decision

FieldOps AI will use **Clerk for authentication** and implement
**authorization in its own backend**.

Authentication answers: *Who is this user, and is their identity/session
valid?*

Authorization answers: *What is this authenticated identity allowed to
do in FieldOps AI, on which resources, and under what conditions?*

Clerk provides identity and authentication infrastructure. FieldOps AI
remains responsible for business roles, permissions, resource ownership,
tenant boundaries, approval authority, technician access, and tool
permissions.

This document defines the intended design. Exact Clerk configuration,
API routes, frontend integration, and permission implementation details
can be refined during implementation.

## 2. Responsibilities and Boundaries

### Clerk responsibilities

Use Clerk for: - sign-up/sign-in and identity verification flows; -
credential and password handling; - session lifecycle; - supported MFA
and authentication methods; - frontend authentication SDKs; - issuing
signed session tokens/JWTs; - identity-provider user lifecycle and
profile basics.

FieldOps AI should not store or manage user passwords.

### FieldOps AI responsibilities

Our backend owns: - mapping Clerk identities to internal FieldOps user
records; - internal user status (invited, active, disabled); -
business roles and granular permissions; - customer-account membership
and tenant access; - complaint ownership/access; -
technician-to-work-order access; - admin approval authority; -
authorization for each API operation and agent tool; - audit records of
consequential access and actions.

Clerk authentication does not automatically grant access to FieldOps
resources.

## 3. High-Level Authentication Flow

1.  User signs in through Clerk in the React web client.
2.  Clerk authenticates the user and establishes a session.
3.  The client obtains a Clerk-issued session token suitable for the
    FieldOps API.
4.  The client sends the token to FastAPI using the
    `Authorization: Bearer <token>` header.
5.  FastAPI authentication middleware/dependency validates the token's
    signature and claims using Clerk's configured issuer/JWKS
    information.
6.  Backend extracts the stable Clerk subject (`sub`) and resolves it to
    an internal user record.
7.  Backend checks the internal account is active and loads the
    necessary authorization context.
8.  The endpoint/use case applies permission and resource-level checks.
9.  Only then does the request proceed.

``` mermaid
sequenceDiagram
    participant U as User
    participant C as React Web Client
    participant K as Clerk
    participant A as FastAPI
    participant D as PostgreSQL

    U->>C: Sign in
    C->>K: Authentication flow
    K-->>C: Session established
    C->>A: API request + Bearer token
    A->>A: Verify token signature and claims
    A->>D: Resolve internal user and status
    D-->>A: User + authorization context
    A->>A: Authorize action and resource
    A->>D: Execute permitted use case
    D-->>A: Result
    A-->>C: Response
```

## 4. Token Validation

The backend must validate Clerk tokens; decoding a JWT without verifying
it is not authentication.

At minimum, validation must enforce: - signature using the expected
Clerk signing keys/JWKS; - allowed signing algorithm(s), not an
algorithm selected blindly from the token; - expected issuer; - expected
audience, if configured for the API; - expiration (`exp`); - not-before
(`nbf`), if present; - correct token type/claims for the intended
session-token use; - a valid subject (`sub`) identifying the Clerk user.

**Decision (ADR 0005).** Only Clerk's standard browser session tokens are
accepted: RS256, with `exp`, `nbf`, `iat`, `iss`, `sub`, `sid`, and
`azp`. `azp` must be one of our frontend origins
(`CLERK_AUTHORIZED_PARTIES`). A token is refused if it has no `azp`, has
an audience, belongs to a pending session, or was made by someone
impersonating the user. No token template or custom claim is used.

Use Clerk's documented token configuration and SDK guidance. JWKS keys
should be cached appropriately and refreshed for key rotation. Do not
fetch signing keys on every request, and do not accept arbitrary issuers
or token types.

Never log raw bearer tokens or session secrets.

## 5. Internal User Identity

Clerk's user ID is the external identity key. FieldOps should have its
own internal user record.

Suggested relationship:

**users** - internal UUID (primary key) - `clerk_user_id` (unique,
stable external identifier) - account status
(invited/active/disabled) - display/profile fields required by the
application - created/updated timestamps

The internal UUID is used for application foreign keys. The Clerk ID is
used to resolve the authenticated identity.

Do not use email as the identity key. Email can change and may not be
globally unique or permanently verified. Do not let a client choose the
internal user ID it acts as.

### Identity provisioning

When an authenticated user first accesses FieldOps: - resolve their
Clerk ID to an internal user; - automatic provisioning is off: an unknown identity
links only through a valid invitation (below); - assign no
elevated role by default; - associate customer/technician/admin roles
only through trusted business processes; - enforce internal
disabled status even if Clerk still considers the identity
authenticated.

Clerk webhooks may synchronize user lifecycle/profile changes, but
webhooks must be signature-verified, idempotently processed, and treated
as a synchronization mechanism rather than the only security control.
The API should still check internal status.

### Invitation-only sign-up and first sign-in

**Decision:** public sign-up is closed in Clerk. A person can create a
Clerk account only through an invitation. An admin adds people, and the
system emails the invitation.

1.  **Add the person.** An admin creates a technician or customer contact
    (screen or CSV import). This creates a `users` row with status
    `invited`, no Clerk ID, and the technician profile or account
    membership (Doc 03 §4.17). Nothing is emailed yet. An import never
    sends email by itself.
2.  **Send the invitation.** The admin invites one person or a selected
    group (`user:manage`). The use case saves the invitation
    (`pending_send`) and an outbox event in one transaction. A worker then
    calls Clerk's invitation API (Clerk sends the email), with a redirect
    to the app and the FieldOps invitation ID in the invitation metadata,
    and marks it `sent`. Failures are retried, then shown as `failed`. No
    Clerk call happens inside the database transaction. If the email
    already belongs to a user with a Clerk ID, no Clerk invitation is
    created and the invitation is marked `sent` directly.
3.  **Sign up.** The person follows the link and signs up in Clerk.
4.  **First sign-in links the account.** On the first request with an
    unknown Clerk subject, the backend looks for a `sent`, unexpired
    invitation whose email equals the Clerk-verified primary email, read
    from Clerk's Backend API before any transaction starts. For each match
    (two organizations may have invited the same person), one idempotent
    transaction sets `clerk_user_id`, sets the user `active`, marks the
    invitation `accepted`, activates the membership, and writes an audit
    event. If none matches, no internal
    user is created and the API returns 403 with code
    `ACCOUNT_NOT_PROVISIONED` (Doc 09 §26.1). An existing user with the
    same verified email claims a pending invitation the same way at their
    next `GET /me`.
5.  **Safety rules.** Link only on a Clerk-verified email, never on
    anything the client sends. Never link to a user that already has a
    different Clerk ID. An invitation links once. Expired and revoked
    invitations never link.
6.  **Lifecycle.** Invitations expire (configurable; suggested 14 days).
    Resend keeps the same invitation row, adds one to its resend count,
    cancels the Clerk invitation of the old email, and issues a new one.
    Expired and failed invitations can be sent again. Revoke cancels the
    Clerk invitation and blocks linking. The person can be invited again
    later, with a new invitation. Nobody who is switched off is invited.

**Deactivation.** The backend status is authoritative: a `disabled` user
is refused on every request even if Clerk still accepts the token. The
deactivation use case also asks Clerk to revoke the person's sessions,
best effort; a failure does not undo the deactivation and is retried. A
technician with open assignments cannot be deactivated until the work is
reassigned; the error lists the work orders. Deactivation is reversible,
and history is kept.

**Deleted on request** (Phase 12, Part G, ADR 0016). `python -m app.commands erase` is the only thing that sets `disabled`. It
removes the link to Clerk, empties the name, the address and the number, and revokes open invitations, so nobody can sign
in with this record again. A worker then deletes the account at Clerk. An invitation to the same address makes a new person.
When another organization knows the person too, only the memberships of the one that was asked end.

## 6. Authorization Model

Use a combination of:

1.  **Role-Based Access Control (RBAC)** for broad capability grouping.
2.  **Resource/relationship-based checks** for access to specific
    complaints, work orders, customers, and approvals.
3.  **Business-state checks** to determine whether an action is valid at
    the current lifecycle stage.

Roles alone are insufficient. For example, a technician role does not
mean a technician can read every work order in the system.

### Initial roles

Roles: - `customer` - `technician` - `admin`

Staff roles (`technician`, `admin`) are granted through
`organization_members` (Doc 03 §4.0). The customer role derives from
`customer_account_members`; every customer account belongs to exactly one
organization. A user may hold memberships in several organizations; the
active organization is selected per session (`X-Organization-Id`,
validated against memberships) and defaults to the only membership.
With several memberships and no choice, `GET /me` returns no active
organization and every other endpoint returns `ORGANIZATION_REQUIRED`.
A platform-level super-admin is out of MVP scope.

These are internal FieldOps roles, not trusted values supplied by the
client or automatically copied from Clerk profile metadata.

A user may have more than one role if the product explicitly permits it,
but multi-role behavior must be designed deliberately. Avoid assuming
that a person can switch into an unrestricted role simply because
multiple role labels are present.

### Permissions

Define permissions as explicit application capabilities, for example:

  ---------------------------------------------------------------------
  Permission                         Description
  ---------------------------------- ----------------------------------
  `complaint:create`                 Create complaint through
                                     authorized intake

  `complaint:read_own`               Read complaints accessible to the
                                     customer

  `complaint:read_assigned`          Read complaints/work linked to the
                                     technician's assignment

  `complaint:read_all`               Read complaints within admin scope

  `complaint:approve`                Approve a complaint when policy
                                     permits

  `complaint:reject`                 Reject a complaint when policy
                                     permits

  `assignment:propose`               Propose technician assignment

  `assignment:approve`               Approve a proposed assignment

  `assignment:reject`                Reject an assignment review, or
                                     release an assigned technician

  `work_order:read_all`              Read work orders within admin scope

  `work_order:read_assigned`         Read work orders assigned to the actor

  `work_order:update_assigned`       Update an assigned work order

  `evidence:upload_assigned`         Upload photos and files for the
                                     work order that the technician is
                                     responsible for, while the work is
                                     under way

  `report:review`                    Review completion report

  `user:manage`                      Manage users/roles, subject to
                                     safeguards

  `complaint:request_changes`        Ask the customer for more
                                     information

  `work_order:create`                Create a work order for an
                                     approved complaint
                                     (system/workflow actor)

  `conversation:create`              Open a conversation within
                                     permitted scopes

  `conversation:read_own`            Read conversations the actor
                                     participates in

  `notification:read_own`            Read what the actor was
                                     notified of, and mark it as
                                     read

  `knowledge:read`                   Retrieve authorized knowledge

  `knowledge:manage`                 Upload, publish, and revoke
                                     knowledge documents

  `information_request:read`         Read information requests
                                     addressed to the actor (admins:
                                     the organization's)

  `information_request:respond`      Answer a request addressed to the
                                     actor

  `information_request:create`       Create or cancel information
                                     requests (admins and system
                                     actors)

  `setup:read`                       Read setup data: skills, regions,
                                     asset types, technicians,
                                     customers, assets, invitations,
                                     imports

  `setup:manage`                     Create and edit setup data and run
                                     CSV imports

  `availability:update_own`          Record or cancel the technician's
                                     own time off

  `complaint:update_own`             Add notes, photos, and files to an
                                     open complaint of the customer's
                                     account; after the end, only a draft
                                     for a reopening within the window

  `complaint:cancel_own`             Cancel, or ask to cancel, a complaint
                                     of the customer's account, within
                                     the status rules

  `complaint:resolve_own`            Confirm a complaint is fixed, say
                                     it is not fixed, or reopen a
                                     completed complaint within the
                                     reopen window

  `complaint:cancel`                 Admin: cancel a complaint in scope,
                                     mark it as a duplicate, and decide
                                     cancellation requests

  `complaint:update`                 Admin: set the priority and correct
                                     the severity or the asset of an open
                                     complaint

  `lifecycle:advance`                Take the workflow's steps: prepare an
                                     assignment review, ask a technician
                                     for missing details, finish a work
                                     order (workflow actor)

  `complaint:auto_close`             Close a complaint whose customer did
                                     not say in time whether it is fixed
                                     (system actor)

  `information_request:remind`       Remind a customer once of a question
                                     without an answer (system actor)
  ---------------------------------------------------------------------

This is a starting vocabulary, not necessarily a requirement to build a
complex permission administration UI in the first release.

Roles map to permissions in backend policy/configuration or
database-managed permission tables, depending on the expected need for
runtime administration.

### Which role has which permission

The backend holds this table in code (`app/application/permissions.py`), and a test compares the two.
A person with several roles gets the permissions of each. `work_order:create` and
`lifecycle:advance` belong to the workflow, not to a person. With `lifecycle:advance` it reaches
every complaint and work order of its organization, and nothing else. `complaint:auto_close`
belongs to the command that closes unconfirmed complaints; it reaches complaints, not work orders.

| Permission | Customer | Technician | Admin |
|---|---|---|---|
| `complaint:create` | yes | | |
| `complaint:read_own` | yes | | |
| `complaint:read_assigned` | | yes | |
| `complaint:read_all` | | | yes |
| `complaint:approve` | | | yes |
| `complaint:reject` | | | yes |
| `complaint:request_changes` | | | yes |
| `complaint:update_own` | yes | | |
| `complaint:cancel_own` | yes | | |
| `complaint:resolve_own` | yes | | |
| `complaint:cancel` | | | yes |
| `complaint:update` | | | yes |
| `assignment:propose` | | | yes |
| `assignment:approve` | | | yes |
| `assignment:reject` | | | yes |
| `work_order:create` | | | |
| `work_order:read_all` | | | yes |
| `work_order:read_assigned` | | yes | |
| `work_order:update_assigned` | | yes | |
| `evidence:upload_assigned` | | yes | |
| `report:review` | | | yes |
| `user:manage` | | | yes |
| `conversation:create` | yes | yes | yes |
| `conversation:read_own` | yes | yes | yes |
| `notification:read_own` | yes | yes | yes |
| `knowledge:read` | yes | yes | yes |
| `knowledge:manage` | | | yes |
| `information_request:read` | yes | yes | yes |
| `information_request:respond` | yes | yes | |
| `information_request:create` | | | yes |
| `setup:read` | | | yes |
| `setup:manage` | | | yes |
| `availability:update_own` | | yes | |
| `lifecycle:advance` | | | |
| `complaint:auto_close` | | | |
| `information_request:remind` | | | |

Customers use `knowledge:read` only through their assistant, and it finds only documents for customers.

## 7. Resource-Level Authorization

Every resource access must be checked against the authenticated user's
relationship to that resource.

### Customer

A customer may: - access conversations they are authorized to access; -
create complaints for their authorized customer account; - read
complaints associated with that account, subject to membership and
business policy; - receive updates about their complaints.

The backend derives the account scope from verified membership. It must
not trust an account ID sent by the client or generated by the model
without checking membership.

Any member of a customer account may confirm that a
complaint is fixed, say it is not fixed, reopen it within the window,
cancel it (or ask to cancel it), and add notes to it
(`complaint:update_own`, `complaint:cancel_own`,
`complaint:resolve_own`). The use case checks the account membership and the
status rules in Doc 03 §4.18 on every call.

They read the report about a finished job of that account, and open the
files that an admin shared with it (ADR 0015). They never see the
technician's own report, name, notes, or other files.

### Technician

A technician may: - view work orders assigned to them and accessible at
the current state; - submit updates for their assigned work; - upload
evidence to work they are authorized to work on; - access only necessary
customer/asset details for performing that job.

Being a technician must not grant broad access to every customer,
complaint, attachment, or technician profile.

A technician may record and cancel their own time off
(`availability:update_own`); the use case checks that the profile belongs
to the actor. They cannot edit their own skills, regions, or work hours,
or anyone else's data.

### Admin

Admins may access operational queues and perform management actions
according to their assigned permissions and scope.

Sensitive actions such as role changes, approval decisions,
reassignment, or disabling users should be audited. If the organization
later needs separation of duties, enforce it (for example, preventing an
actor from approving their own request).

### Notifications

A notification belongs to one person, in one role (`notification:read_own`, ADR 0015).
These rules apply to the list, the number, and marking as read, on every request:

- Only this person can read or mark it. For everybody else, also a colleague, another
  admin, or another organization, it is `404`.
- The person must still have the role. A customer must still belong to the customer
  account of the complaint.
- A technician who lost the job keeps the message, but it has no link to the job. What
  happens later is only for the technician who has the job then.
- It opens nothing by itself. The page of the complaint, job or review checks the access
  again.

### Conversations

A conversation belongs to the person who opened it, in one of their roles
(`conversation:read_own`, ADR 0009). These rules apply to the list, the
details, the messages, and every change, on every request:

- Only this person can read it. Colleagues of the same customer account,
  other admins, and other organizations get the same `404` as for a
  conversation that does not exist.
- The person must still have the role of the conversation. A customer must
  still belong to the customer account that it is about.
- Opening one about a complaint or a job needs access to that complaint or
  job at that moment. In the conversation the person has only the rights of
  its role, also when they have more roles.
- A technician who lost the job can still read the conversation about it.
  They can no longer write in it or rename it. After finishing a job, the
  technician keeps it.

| Role | Scopes that it can open |
|---|---|
| Customer | `complaint`, also for a new problem |
| Technician | `work_order`, `general` |
| Admin | `complaint`, `general` |

Nobody can open `knowledge` yet: a chat only for questions about manuals follows after the app is complete. Until then they are asked in the other chats (ADR 0014).

## 8. Authorization in Application Use Cases

Authorization should be enforced in the backend application layer, not
only in the frontend or route definitions.

A request flow should establish an authenticated principal, then pass a
clear actor/context into the application use case.

Illustrative shape:

``` python
class AuthenticatedPrincipal:
    actor_type: str              # user, system, or workflow (§10)
    user_id: UUID | None         # always set for a user
    clerk_user_id: str | None    # set for a signed-in user
    roles: set[str]
    permissions: set[str]
    organization_id: UUID        # active organization (tenant)
    account_ids: set[UUID]       # customer accounts the actor may act for
```

This is the canonical actor-context shape; Docs 05 and 11 use the same
fields (`actor_id` = `user_id`). The exact class layout is an
implementation detail. Avoid passing a
huge authorization context everywhere; load only the context needed by
the use case.

Use cases should make authorization explicit. For example: -
`CreateComplaint` requires complaint creation permission and valid
customer-account context. - `ApproveComplaint` requires approval
permission, access to the approval, and a pending state. -
`SubmitWorkUpdate` requires technician identity, assignment access, and
a valid work-order state. - `UploadJobFile` requires `evidence:upload_assigned`, the
work order that the technician is responsible for, and a state where the
work is under way, then checks the file (`UploadComplaintFile` does the
same with `complaint:update_own` and the customer's own complaint). Reads
of files need `complaint:read_*` and the same record rule, and in addition
a customer sees only the files of the customer side (Doc 09 §12.4). A form
that names files checks that each one is a draft of the same person,
complaint, side, and job.

Do not rely on a route having checked permission if the use case is also
invoked from an agent tool, background task, or another internal entry
point. Each execution path must have a trusted actor/context and policy
enforcement.

## 9. AI Agent and Tool Authorization

The AI agent is not a user and does not possess independent authority.

Agent tools execute server-side application operations. A chat request
must resolve authorization and context before an agent configuration is
selected and run. The tool runtime receives a trusted server-side
execution context from the chat request or workflow, including, as
applicable:

-   the authenticated internal actor ID and verified Clerk identity;
-   the effective role and permissions;
-   the conversation ID and conversation purpose;
-   linked complaint and work-order IDs;
-   the tenant and account scope, and the authorized entity scope;
-   the correlation ID and workflow reference (for correlation only);
-   the allowed action scope, where needed.

The model must not be able to forge or override this context by putting
identity or permissions in tool arguments. It must not choose its own
role, conversation ownership, complaint scope, or work-order scope.

No agent tool creates or edits setup data (skills, regions, asset types,
technicians, customers, assets, invitations, imports) in the MVP. Agents may read it through the existing query tools
(`get_customer_assets`, `list_technicians`, `get_technician_availability`).
Setup changes happen only through admin screens and CSV import (Doc 09
§26).

### Role-specific rules

A role-specific tool allowlist is an additional restriction, not a
replacement for backend authorization. Each tool use authorizes the
requested operation against current authoritative state. Tool
authorization has three layers:

1.  A role and scope allowlist selected server-side.
2.  Application use-case authorization and resource checks.
3.  Validation of action-specific business rules and confirmation policy.

-   **Customer Agent:** customer and account ownership and conversation
    access are checked. Only customer-visible complaint data is returned.
-   **Admin Agent:** the admin's scope and the specific permissions are
    checked for the linked complaint and the action. Admin access does
    not imply unrestricted use of every tool. In a general conversation,
    queries are scoped to the organization, and the query services
    enforce the admin's actual permissions and any finer resource
    constraints.
-   **Technician Agent:** the technician's assignment to the linked work
    order and the permitted complaint context are validated, and they are
    rechecked when a consequential operation occurs. In a general
    conversation, work management is self-scoped by default. Tools such
    as `get_my_work_orders` and `get_my_schedule` derive the technician's identity from trusted server context and never
    accept a model-supplied technician ID. Access to a specific work order
    is checked on every tool call, not only when the conversation is
    created.

A role-specific assistant gains no broader permission from being
conversational or from having a tool available. General read tools return
minimal authorized DTOs, with pagination and filtering, and do not include
sensitive information merely because it could help the model answer.
Cross-role transcript access is prohibited unless a specific policy and
use case authorize it. If a conversation is resumed under a different
actor, role, organization, or authorization state, access is revalidated;
authorization captured when the conversation was created is never relied
on.

### `create_complaint()`

-   The customer identity and account scope come from trusted server
    context.
-   The tool input contains complaint details gathered in conversation,
    not user identity or role.
-   It only prepares a card (`complaint:create`). The customer's click creates
    the complaint, with the rights that this person has then (ADR 0010).
-   The account comes from the equipment. If the equipment is not on the list
    and the person has several accounts, the person chooses one on the card,
    never the model. The backend accepts only an account of this person.
-   Every text is an exact part of what the customer wrote in this chat.
-   The complaint and its link to the conversation are saved in one
    transaction. From then on only members of the account of the complaint see
    the conversation.
-   Two clicks, in whatever tab, create one complaint.

### Permissions of the tools

Every tool names at least one permission of its role (Phase 12, Part C). Without it, the tool is neither offered nor
run. The use case behind it checks again. `record_review_decision` needs only `complaint:read_all`, because the
decision is not known before the model asks: the right of the decision (`complaint:approve`, `complaint:reject` and so
on) is checked when the card is made and again at the click. A test goes through all tools.

### Closing-the-loop tools

`check_similar_complaints`, `add_complaint_note`, `cancel_complaint`, and
`reopen_complaint` (Doc 09 §27.8) take the account and actor from trusted
context, never from model arguments. `cancel_complaint` and
`reopen_complaint` change state, so they are confirmation-gated, and so is
`submit_requested_information` (ADR 0010): the tool only prepares the change
and puts a card into the chat. The customer confirms it with a button, and
then the same code as behind the form runs, without the model, with the
rights of the person who clicks. It checks permission and status again. A
written "yes" confirms nothing. The agent may say that something was done only
when the facts of a later answer show that the customer has confirmed it.
`add_complaint_note` saves at once, but only a text that the customer has
written in this chat, which the backend checks. A chat about one complaint
can change only this complaint. Confirming needs `conversation:create`, and
then the permission of the action itself. No agent tool lets an admin cancel a complaint on their own
initiative or mark a duplicate; those are screen actions (`complaint:cancel`). A card can
approve what a customer has asked for: `record_review_decision` also covers requests to cancel
(Doc 09 §15).

### Approval tools

The AI may prepare or explain an approval request, but it must not
impersonate an admin or approve/reject an action unless a specifically
designed automation policy grants that capability. In the described
product, complaint and technician assignment decisions are human
approval gates.

### Technician tools

Technician-facing agent tools must verify the technician is
assigned/authorized for the target work order before reading or changing
its data.

Treat LLM output as untrusted input. Validate tool arguments and
authorize every operation independently of the model's reasoning.

## 10. Background Tasks and Workflow Actors

Celery tasks and resumed LangGraph workflows may execute without an
active HTTP request. They still need an explicit, auditable execution
identity.

Use distinct actor categories, such as: - human user; - system
service; - workflow/agent acting within a delegated scope.

Persist the initiating actor and relevant authorization scope with the
workflow/task when needed. On execution, re-check current business state
and permissions for sensitive actions rather than assuming authorization
from the time the task was queued.

A system task should use narrowly scoped service permissions, not an
all-powerful generic admin identity.

## 11. Frontend Responsibilities and Limits

The React web client may: - use Clerk SDKs for sign-in/session UI; - display
UI based on the current user's role/permissions; - hide or disable
actions the user cannot perform; - route users to appropriate screens.

Frontend permission checks are for UX only. They are not security
boundaries. Every protected API operation must be authorized on the
backend.

Do not store long-lived secrets or backend service credentials in the
browser. Use Clerk's supported client/session mechanisms and the API's
bearer-token flow.

## 12. Admin and Role Management

Role assignment is a privileged operation.

Initial safeguards: - do not assign admin privileges from public sign-up
metadata; - use a controlled bootstrap process to create the first
admin; - require explicit authorization to grant, revoke, or modify
roles; - audit role changes with actor, target, old/new roles, time, and
reason; - prevent accidental removal of the last active admin, if the
product requires a minimum; - consider MFA or stronger authentication
for privileged actions through Clerk's supported capabilities; - protect
sensitive admin actions against CSRF/session abuse according to the
chosen auth flow.

**First admin.** A platform operator runs a management
command on the server (for example `create-organization --name ...
--admin-email ...`). In one transaction it creates the organization, an
`invited` admin user and membership, and an invitation, and writes an
audit event. It sends the first Clerk invitation itself, because it runs outside the API and before any worker exists. It is the only way to create an organization in the MVP. It
is not an API endpoint, and it needs server access, not an app login. The
first admin then signs in through the invitation like everyone else. Later
admins are invited by an existing admin (`user:manage`), and the
last-active-admin safeguard above applies. If Clerk does not send the
email, `send-invitation <id>` tries again without sending it twice.

**Changing staff.** An admin (`user:manage`) changes a role or switches a
membership off and on, always with a reason (Doc 09 §26.10). This affects
only their own organization and works from the person's next request. An
admin cannot set `users.status` to `disabled`, because that closes every
organization the person belongs to.

Clerk metadata can hold identity-provider attributes, but FieldOps
authorization should use backend-controlled records. Do not treat
user-editable metadata as a trusted role store.

## 13. Webhooks and Identity Synchronization

If Clerk webhooks are used to synchronize user creation, updates, or
deletion: - verify webhook signatures using Clerk's documented
mechanism; - reject invalid signatures; - deduplicate webhook events
using event IDs; - process idempotently; - record processing
status/errors; - avoid trusting webhook payloads without verification; -
keep the internal account status check in the request path.

Webhook synchronization should not create a window where a stale or
delayed event grants access to a disabled user.

## 14. Database and Security Considerations

-   Keep the unique Clerk identity mapping in the internal user table.
-   Store internal roles, memberships, technician relationships, and
    permissions in the application database or another
    backend-controlled configuration.
-   Enforce tenant/resource scoping in queries and application policies.
-   Consider PostgreSQL Row-Level Security (RLS) as defense-in-depth
    only after its transaction/session-context design is clear. It is
    not a substitute for application authorization.
-   Use least-privilege database credentials for API, worker, and
    migration processes where feasible.
-   Avoid logging bearer tokens, session cookies, secrets, or excessive
    personal data.
-   Audit security-sensitive actions and authorization failures at a
    useful level without leaking resource details to unauthorized
    callers.

## 15. Failure Behavior

-   Missing or invalid token: return unauthenticated response (typically
    HTTP 401).
-   Authenticated but insufficient permission: return forbidden response
    (typically HTTP 403), or a not-found response when deliberately
    required to avoid resource-existence disclosure.
-   Disabled internal user: reject access regardless of valid Clerk
    session.
-   Unknown internal identity: provision through the controlled path or
    deny; never silently grant a role.
-   Stale/invalid resource scope: reject and re-evaluate.
-   Clerk/JWKS transient outage: behavior depends on cached key
    availability and token validity; do not bypass verification to keep
    the service running.
-   Authorization service/database unavailable: fail closed for
    protected actions.

Use consistent error contracts, but avoid revealing sensitive
authorization details.

## 16. Decisions and open items

**Decided**

-   A customer account belongs to one organization and may have several users (§7).
-   Tenant boundaries are enforced in the application layer with a mandatory `organization_id`. PostgreSQL RLS is deferred (Doc 03 §4.0).
-   Permissions use the `resource:action` catalog in §6, maintained in code.
-   The first admin of an organization is created by a bootstrap command (§12).
-   Users are provisioned by invitation only (§5).
-   Clerk session tokens are verified by our own code, without a token template or audience (§4, ADR 0005).
-   A person can have a staff role and the customer role in one organization, and their permissions combine (§6).
-   The backend `disabled` status is authoritative, and Clerk sessions are revoked on a best-effort basis (§5).

**Still open**

1.  Admin permission granularity and separation-of-duties requirements.
2.  Which authorization context must be persisted for workflows and
    background tasks.
3.  Exact identity and webhook synchronization policy.

## 17. Summary

-   Clerk handles authentication and identity/session infrastructure.
-   FieldOps AI owns internal users, roles, permissions, memberships,
    and resource authorization.
-   The backend validates Clerk tokens and maps the authenticated Clerk
    subject to an internal user.
-   Roles provide broad capabilities; resource ownership/assignment and
    business-state rules determine access to individual records and
    actions.
-   The frontend may improve UX with permission-aware controls, but the
    backend is the security boundary.
-   AI agents and tools operate under trusted, delegated execution
    context; model arguments cannot establish identity or permission.
-   Background workflows require explicit actors and scoped permissions.
-   Admin decisions, role changes, and sensitive operations must be
    audited.
-   Authorization fails closed when verification or policy checks cannot
    be completed.
