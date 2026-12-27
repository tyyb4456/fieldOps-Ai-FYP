# ADR 0016 — Production readiness

- **Status:** Accepted (2026-12-27)
- **Date:** 2026-12-27
- **Deciders:** Project owner
- **Related docs:** Doc 03 §15; Doc 08 §14.4, §19; Doc 11; Doc 12 Phase 12; ADR 0014, ADR 0015

## Context

Phase 12 makes the app ready for real use. Some of its work needs a server, an account or money, and there is none of
them yet. The owner accepted the plan with its defaults on 2026-12-27, with one change: everything that costs money,
and the licence, waits until development is complete.

## Decision

### The plan

1. **Nine parts, A to I**, that need no server, no account and no money (Doc 12, Phase 12). What needs one of them is
   not a part. It is in the list "After development is complete" in Doc 12.
2. **The licence is decided after development.** Until then the repository has no licence file, and the app has no link
   to its source. So nobody else may use the app over a network before that decision.
3. **ClamAV** scans files on a server, in a container of its own (`clamav/clamav:1.5.5`). A file that is too big to be
   scanned counts as not scanned. (B)
4. **The processes that open a PDF get no network** on Linux. If the block does not work, the file is not opened.
   Windows has no such block, and is only for development. (B)
5. **No cloud store in this phase.** One server with one disk, and a copy of the backup somewhere else, is enough. A
   cloud store is needed when several machines share the files, or when the platform has no disk of its own. This
   replaces the earlier plan to choose one before a server is used (ADR 0015, decision 3).
6. **Limits for each person:** 300 requests and 20 searches a minute; 10 new complaints, 20 notes, and 10 cancellations
   or reopenings an hour. Without Redis the app goes on without them. (D)
7. **Audit entries cannot be changed**, also not in the database. Opening a file is written to the log with the ID of
   the person, and not to the audit. (C, E)
8. **Our own command and health check** show the state of the background work. No Prometheus and no Grafana. (E)
9. **At most 6 hours of data may be lost (RPO), and the app is back within 4 hours (RTO).** So there is a backup every
   6 hours, and one before each release. (F)
10. **How long data is kept:** files and the text of chats 24 months after the end of the complaint, audit entries 36
    months, and logs, backups and technical records 30 days. A regular job first only shows what it would delete. (G)
11. **The pilot can start without a model.** The chat and the investigation by a model stay off for real customers until
    the evaluation with a paid model. The form is enough to report a problem.

### Part A as built

12. **Two scans in a workflow of their own** (`.github/workflows/scans.yml`): `uv audit` for Python and `npm audit` for
    both npm packages. They run for every pull request, for `main`, and every Monday, because new weak points become
    known without any change here. Both tools are built in, so there is no new package.
13. **What stops a merge:** for npm "high" and "critical". `uv audit` knows no such levels, so there everything does.
14. **An exception is only for a weak point without a fix**, with its reason beside it, and it ends by itself when there
    is a fix (`--ignore-until-fixed`). There is one: `GHSA-rr9w-vmjp-9cg9` in Pillow, in `ImageMath`, which the app does
    not use.
15. **`uv audit` is experimental**, so the version of `uv` is fixed in this workflow.
16. **`REDIS_URL` is a secret like `DATABASE_URL`**, because on a server it has a password in it.
17. **The text of an email can change between two attempts**, for example with an update of the app. Resend then refuses
    the old key. The first email may have arrived, so admins now read "it may have arrived" and not "refused", and "Send
    again" uses a new key. Before, it failed again for up to 23 hours.
18. **The documentation of Resend was compared** with the code on 2026-12-27
    ([keys](https://resend.com/docs/dashboard/emails/idempotency-keys),
    [errors](https://resend.com/docs/api-reference/errors)). A key works for 24 hours, and the name of the error for a
    request that is still being sent is right. It does not say whether an error is remembered for a key.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| `pip-audit` | Not experimental | One more package | `uv audit` is already there |
| Scans as a part of `ci.yml` | One file | The weekly run would repeat all tests | Decision 12 |
| Only a warning for a weak point | Never stops work | Nobody reads it | Decision 13 |
| Prometheus and Grafana | Better pictures | Several more programs on one server | Too much for a pilot |
| AGPL-3.0 now | Settled early | Hard to take back, and open questions | Decision 2 |

## Consequences

- **Positive:** a known weak point in a package is seen within a week, and before each merge.
- **Negative / risks:** a new weak point can stop a pull request that did not cause it. One server means that the app is
  away when the server is.
- **Follow-up work:** Parts B to I, and the list "After development is complete" in Doc 12.

## Documents updated

For Part A:

- Doc 03 §15 — the store for files, and how long data is kept.
- Doc 08 §14.4 — a key that belongs to another text.
- Doc 11 §8.4, §19.3 — replacing secrets, and the scans.
- Doc 12 — the parts of Phase 12, and the list "After development is complete".
- ADR 0015 — what the documentation of Resend says.
- `README.md` — the scans.
- `00_changelog.md` — revision 2.51.
