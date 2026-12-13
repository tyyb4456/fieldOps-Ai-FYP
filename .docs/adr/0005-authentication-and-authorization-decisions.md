# ADR 0005 — Authentication and authorization decisions

- **Status:** Accepted (2026-12-12)
- **Date:** 2026-12-12
- **Deciders:** Project owner
- **Related docs:** Doc 02 §2.9; Doc 03 §4.17; Doc 04 §4–§6, §12, §16; Doc 08 §14.2; Doc 09 §4.1, §7, §26; Doc 12 Phases 2, 4, 4.5; ADR 0003, ADR 0004

## Context

Phase 2 connects Clerk identities to our own users, organizations, and permissions. Doc 04 left the Clerk configuration
and some rules open, and a few details differed between documents.

## Decision

1. **Session tokens are verified in our code with PyJWT,** using Clerk's public keys. Keys are cached for an hour. An
   unknown key ID causes a new download, at most once every 30 seconds, so key rotation works and invented key IDs
   cannot flood Clerk. Only RS256 is accepted.
2. **A token must be a browser session token of our own frontend.** `exp`, `nbf`, `iat`, `iss`, `sub`, `sid`, and `azp`
   are required, and `azp` must be in `CLERK_AUTHORIZED_PARTIES`. Refused: a token without `azp`, with an audience, with
   a pending session, or made by an impersonating operator.
3. **Clerk says only who someone is.** Clerk Organizations, roles, and metadata are not used. Our invitation ID is in the
   Clerk invitation's metadata only to find the same invitation again after an unclear outcome. Access never depends on
   it.
4. **The email is read from Clerk's Backend API, not from the token,** and only for a person we do not know yet or who
   has an open invitation. The call happens before any transaction. Only a verified primary email counts.
5. **Every open invitation that matches is accepted,** each in its own transaction in its own organization. Two
   organizations can invite the same person before the first sign-in. (Doc 04 said "exactly one".) A row lock on the
   person makes simultaneous first requests safe.
6. **Any endpoint links an unknown person. `GET /me` also accepts new invitations of a known person.** If Clerk is down
   during that second check, the person keeps working in the organizations they have.
7. **Roles combine, permissions come from code.** One person can have a staff role and be a customer in the same
   organization. Doc 04 §6 lists who has which permission, and a test compares it with the code. `work_order:create`
   belongs to the workflow only. `work_order:read_all` is new.
8. **An organization must be chosen when there are several.** `GET /me` then answers with no active organization, and
   every other endpoint with `400 ORGANIZATION_REQUIRED`. An unknown, foreign, or inactive organization in
   `X-Organization-Id` always gives the same `403 ORGANIZATION_ACCESS_DENIED`.
9. **An admin switches off a membership, not a person.** `organization_members.status` becomes `inactive`. The global
   `users.status = disabled` closes every organization, so no organization admin can set it, and Phase 2 has no operation
   for it. Both are checked on every request.
10. **Member administration is two endpoints:** list, and change role or status with a reason and `expected_version`.
    One lock per organization protects the last active admin. A technician with open assignments must be released first.
11. **The operator commands are `create-organization` and `send-invitation`.** The first creates everything in one
    transaction and then asks Clerk to send the email. If that fails, the second one sends it later.
12. **`user_invitations` has no idempotency key.** The unique rule on open invitations and the invitation ID in Clerk's
    metadata already prevent duplicates.
13. **The frontend uses `@clerk/react` with its shadcn theme.** React Router and TanStack Query come in Phase 2 instead
    of Phase 4, because the sign-in pages and the profile need them.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Clerk's Python SDK | Maintained by Clerk | Needs an older `cryptography` than we use; much more than we need | Verification is one small, well-tested class |
| Email in the token (custom claim) | No call to Clerk | Depends on a dashboard setting; email goes into every request | The call happens once per person |
| Clerk Organizations and roles | Ready-made screens | Two sources of truth for access | Doc 04 §2: our backend owns access |
| Link accounts from a Clerk webhook | Works before the first request | Needs a public endpoint, signature checks, and the same code anyway | Not needed for the MVP |
| Cache the person between requests | One query less | A disabled person keeps access for a while | Every request must refuse them |

## Consequences

- **Positive:** a token alone gives no access. Tests and CI need no Clerk account: they sign tokens with their own key.
- **Negative / risks:** every request reads the person and their memberships from the database. A new person cannot sign
  in for the first time while Clerk's API is down. Accounts created by hand in the Clerk dashboard work only with an
  invitation in our database.
- **Clerk settings matter too:** sign-up must be invitation-only and Organizations off. Our backend refuses uninvited
  people even if a setting is wrong.
- **Follow-up work:** Phase 4.5 adds the admin screens, invite, resend, and revoke from a worker, and Clerk session
  revocation on deactivation. A scheduled job marks old invitations `expired`; until then the date alone refuses them.
  Disabling a person globally still needs an operator command.

## Documents updated

- Doc 02 §2.9 — `commands/`, `identity/`, and `organizations/`.
- Doc 03 §4.17 — no idempotency key on invitations; version on staff memberships.
- Doc 04 §4, §5, §6, §12, §16 — token rules, claiming, permission table, commands, closed questions.
- Doc 09 §4.1, §5, §26.1, §26.10 — error codes and member endpoints.
- Doc 12 Phases 2 and 4 — router and TanStack Query.
- `00_changelog.md` — revision 2.3. `README.md` — Clerk setup and the first organization.
