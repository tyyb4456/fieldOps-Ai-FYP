# ADR 0008 — Setup data, invitations, import, and upload decisions

- **Status:** Accepted (2026-12-14)
- **Date:** 2026-12-14
- **Deciders:** Project owner
- **Related docs:** Doc 02 §2.29; Doc 03 §4.17, §7; Doc 04 §5, §6; Doc 08 §13.1, §14.2; Doc 09 §26; Doc 10 §6.4;
  Doc 11 §9.3, §19; Doc 12 Phase 4.5; ADR 0003, ADR 0005, ADR 0006, ADR 0007

## Context

Phase 4.5 lets an admin fill an empty organization without touching the database: setup screens, invitations, CSV
import, and the file upload that moved here from Phase 4. The use cases for setup data exist since Phase 3. The documents
were written before them and contradict each other in a few places.

The phase is built in five parts, named by the project owner. There is no part D.

- **A.** Setup API, setup status.
- **B.** Setup screens, "My time off", editing the required skills of a job.
- **C.** Celery, invitations.
- **E.** File storage, CSV import, import wizard, templates, admin guide.
- **F.** Photo and file upload, the check of the exit criteria.

Each decision names the part that builds it.

## Decision

### Setup data

1. **What is not given stays as it is.** The inputs of the setup use cases know three cases: a value, an empty value that
   clears the field, and nothing. A screen sends only what changed, and an empty cell of a CSV file changes nothing. (A)
2. **A use case is a permission check and a transaction around a function.** One row of a technician file needs several
   changes that must succeed or fail together, so the import calls these functions inside one transaction. The rules are
   in one place for the screens and for the import. (A, E)
3. **A change of status is part of the same edit.** `DeactivateTechnician`, `RetireAsset`, and the like are gone as
   separate use cases. Their rules and audit events stay. A retired asset can be switched back on. (A)
4. **Every create takes an idempotency key,** also where a code would already stop a second record. Otherwise a repeated
   request whose first answer was lost would hear "this code is taken". (A)
5. **Every change gives the same short answer:** ID, version, what happened, and warnings. The screen then reads the
   record again. (A)
6. **Ready for assignments** means: a technician who has signed in has the required skills of an asset type that needs at
   least one, has work hours, and covers a region if the organization uses regions. Invited people do not count yet. Time
   off and a full workload do not matter, because they pass. Two issues were added to the list of Doc 09 §26.7, so that
   "not ready" always has a reason: `NO_ASSET_TYPES` and `NO_TECHNICIAN_READY`. (A)
7. **`NO_DEFAULT_CAPACITY` counts technicians without any limit,** their own or the organization's. (A)
8. **An issue names a screen, not an address.** The app knows its own addresses. Technicians can be filtered by `warning`
   and customers by what is `missing`, so that an issue can lead to exactly the records it counts. (A, B)
9. **A wrong email of an invited person cannot be corrected** in this phase. The admin renames the old employee reference,
   switches the technician off, and adds them again.

### Background work and invitations

10. **Celery runs with two queues,** `general` and `notifications`. `general` does what the documents call maintenance.
    `event_receipts` is unique for an event and its consumer. (C)
11. **Complaints close automatically every hour** through Celery. The command `close-unconfirmed` stays. (C)
12. **Expired and failed invitations can be sent again.** Revoking an invitation does not end Clerk sessions, because the
    person never had one here. (C)

Settled while Part C was built:

- **The dispatcher stays a command of its own.** It runs the stand-in workflow itself, as before, and gives only the
  invitation events to Celery.
- **A retry is a new event with a later time,** not a waiting Celery task. The database is the only place that knows what
  still has to be done.
- **`event_receipts` has no outcome and no link to the event.** The result is on the invitation.
- **A worker claims an invitation before it calls Clerk,** and saves the result only while it holds the claim. The number
  of the send is in the metadata of the Clerk invitation. So a repeated task finds its own invitation, and a resend
  cancels the old one.
- **Clerk allows 100 invitations per hour for the whole application.** Ours is 500 per organization. When Clerk says
  "too many", the rest waits and goes out later. It is not a failure.
- **`switched_off` replaces the outcome `no_email`,** because every person has an email.
- **Admins are in the list of invitations and in the counts of the setup status,** because they are invited too.
- **`POST /admin/administrators` (Doc 09 §26.5) is not built.** No screen needs it yet.

### Import

13. **There is no table for failed tasks, no import notification, and no separate operation to ask about.** The error is
    saved on the import, and the screen asks for the import itself. (E)
14. **An import is applied as the admin who confirmed it.** The worker checks again that this person is still an admin,
    and stops if not. (E)

Found while building Part E:

- **The check is an apply that nobody commits.** One path, so the preview cannot promise something else than the result.
- **What is wrong with the whole file is said at the upload,** not later by a worker.
- **"Changed since the preview" also covers the name and phone of a person,** which have no version of their own.
- **A row is marked as applied in the same transaction as its change.** This replaces an idempotency key for each row.
- **The purge deletes the whole rows,** not only the raw values, because a natural key can be an email address.
- **A known person gets the new name and phone, if they may be edited.** Without this, the same file would change
  something the second time. It is the same function for the screens.
- **`GET /admin/imports` was added,** so an admin finds an import again.
- **Optional columns can be left out, in any order,** and the errors file can be uploaded as it is.

### Files

15. **One request uploads a file,** not two. JPEG, PNG, WebP, and PDF, up to 10 MB each and 20 per complaint. No video. (F)
16. **The complaint is saved first, then its photos are uploaded,** so a bad connection never loses the text. (F)
17. **Who sees a file:** admins see all. Technicians see the files of the customer and those of their own job. Customers
    see the files that came from their own account, not those of the technician. (F)
18. `evidence_ids` can be attached to a complaint, a job, notes, answers, "not fixed", a reopening, and the report. (F)

As built in Part F (contract: Doc 09 §12.4; controls: Doc 11 §9.4):

- **A file for a form is a draft first.** The person uploads it with `draft=true`, and the form names it in `evidence_ids`.
  The form uses it in its own transaction, so a refused or conflicting form leaves the draft for the next try, and a file
  is never part of a form that was not saved. A draft is seen by nobody. Each id must belong to the same person,
  complaint, side, and job.
- **The row comes first.** The upload writes the row as `pending` with its idempotency record, then stores the file, then
  marks it `available`. A repeat with the same key finishes a broken upload. No file is stored that has no row.
- **The side of a file is saved** (`submitted_role`), so the visibility rule does not depend on roles that change later.
  A technician's file always names its job.
- **Downloads go through the API** with an access check. There are no signed links, because the files are in a local
  folder and the API is in front of it anyway. A PDF is always an `attachment`; a photo is shown from its preview.
- **What is kept is a clean copy.** A photo is decoded and saved again: upright, without location or any other metadata.
  The checksum is of the original, for the idempotency check.
- **Unused files are deleted by the hourly job**: drafts after 24 hours (`UNUSED_FILE_HOURS`), unfinished uploads after
  one. A form that comes later is refused with a clear message.
- **No virus scanner in the MVP.** Doc 11 §9.4 says why, and when it is decided.
- **Migration 0014 holds more than the file name:** `submitted_role`, `used_for`, `used_by_id`, their checks, and two
  indexes. Old rows get `file` and the side of their job. The project owner was told before.

### Limits, packages, migrations, tests

19. **Limits are settings:** 500 invitations and 20 imports per hour and organization, 60 files per hour and person. (C, E, F)
20. **New packages:** `celery` (C) and `Pillow` (F). No new package for the frontend.
21. **Migrations:** `event_receipts` and a claim column for invitations (C), `import_jobs` and `import_rows` (E), the
    original file name of evidence (F). Part A needs none.
22. **The demo and the browser tests run the worker code without Celery** and with a fake Clerk, so an invited person can
    sign in there. Integration tests prove Celery with a real Redis. (C)

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| `PATCH` replaces the whole record | No third case in the inputs | A forgotten field or an empty cell deletes data | An import must never clear something by accident |
| The import calls the use cases one by one | No change to them | A technician could be saved with half of their data | One row is one change |
| Keep separate use cases for each status | Small classes | A `PATCH` with a name and a status would need two transactions | One edit, one transaction |
| Return the whole record after each change | One request less | Another shape for every endpoint, and old values after a repeated key | The screen reads it again anyway |
| Count invited technicians as ready | Ready sooner | They get no jobs before their first sign-in, so it would not be true | The status must be honest |

## Consequences

- **Positive:** the screens and the import cannot drift apart, because they run the same functions.
- **Negative / risks:** the setup status reads all technicians of an organization. That is fine for hundreds, and it has
  to be measured before an organization with many thousands.
- **Follow-up work:** correcting the email of an invited person; a cloud store, a retention time, and a virus scanner
  for files (Doc 11 §9.4).

## Documents updated

- Doc 02 §2.29 — use cases, shared transactions.
- Doc 09 §12, §26.1 to §26.4, §26.7 — as built.
- Doc 10 §6.4 — where the links of the setup home come from.
- Doc 12 Phase 4.5 — parts.
- With Part C: Doc 02 §2.9, §2.29; Doc 03 §4.15, §4.17, §7; Doc 04 §5; Doc 08 §6, §8, §12, §14.2, §14.3, §15, §17, §21;
  Doc 09 §26.1, §26.5; Doc 10 §6.4; Doc 11 §9.3; Doc 12 Phase 4.5.
- With Part E: Doc 02 §2.29; Doc 03 §4.17; Doc 08 §13.1, §15; Doc 09 §26.1, §26.6; Doc 10 §6.4; Doc 11 §9.3, §17.2;
  Doc 12 Phase 4.5; `guides/set-up-your-organization.md`.
- With Part F: Doc 02 §2.29; Doc 03 §4.10, §15; Doc 04 §6, §8; Doc 08 §13.2, §15; Doc 09 §12.4, §12.5, §27.4; Doc 10 §12; Doc 11
  §5.1, §9.4; Doc 12 Phase 4.5; `README.md`; `guides/set-up-your-organization.md`.
- `00_changelog.md` — revisions 2.14 to 2.18.
