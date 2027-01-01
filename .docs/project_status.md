# Project status

Where the project stands, for whoever continues it. Update it at the end of each part. Keep it short: the design is in Documents 01 to 12, decisions are in the ADRs, and history is in the changelog.

Last update: 2026-12-31

## Now

- Phases 0 to 11 are complete, and everything of Phase 12 is built. The last work of it (releases, the guides, the rehearsal and the exit check) is merged to `main`.
- **Phase 12 ends when the owner has accepted the risks** in its exit check (Doc 12, Phase 12). There is a line for the date.
- **Development is complete**, except for the chat only for questions about manuals. What comes now is a decision of the owner: the list "After development is complete" (Doc 12, Phase 12), and the risks to accept or to close in the exit check there.
- **The first version:** when CI is green on `main`, the owner makes the tag `v1.0.0` (`guides/release.md`, "Give it a name"). Without a tag there is nothing to install or to release.
- **Trying the app on Railway** (ADR 0018) is built on the branch `feat/railway-staging`. The first deployment began on 2027-01-01 and is not complete. It showed that the backend needs a Dockerfile of its own there (merged). The trial of Railway has too little memory for the whole app, so there is a demo with `RAILWAY_MODE=demo` (branch `feat/railway-demo-mode`). The owner says when the whole app comes back: the guide has the steps.
- Next free numbers: migration `0046`, ADR `0019`, decision `160` in ADR 0016, changelog revision `2.66`. ADR 0017 and revision 2.62 are on `feat/ui1-new-look`.

## Phases

| Phase | Subject | Decisions |
|---|---|---|
| 0.5 | Spikes: workflow and retrieval | ADR 0002 |
| 1 | Backend foundation and database | ADR 0003, 0004 |
| 2 | Sign-in with Clerk, permissions | ADR 0005 |
| 3 | Life of complaints and work orders | ADR 0006 |
| 4 | API contract and web app | ADR 0007 |
| 4.5 | Setup data, invitations, CSV import, uploads | ADR 0008 |
| 5 | Conversations and streaming | ADR 0009 |
| 6 | Agent runtime, Customer Agent | ADR 0010 |
| 7 | Lifecycle workflow | ADR 0011 |
| 8 | Admin Agent | ADR 0012 |
| 9 | Technician Agent | ADR 0013 |
| 10 | Knowledge: documents, search, sources | ADR 0014 |
| 11 | Evidence, reports, notifications | ADR 0015 |
| 12 | Security, reliability, production readiness | ADR 0016 |
| – | A livelier look | ADR 0017 |

## After development is complete

The owner thinks about these only then. The whole list, with what to consider, is in Doc 12, Phase 12, "After development is complete":

- The licence.
- Where the app runs, and the provider of the model for real data.
- Questions about the law, for a lawyer: how long data is kept, and what may stay when somebody asks for its deletion.
- Smaller photos.
- The chat only for questions about manuals.
- What costs money or needs an account: a server, a domain, one real email, and the evaluation with a paid model.

## After Phase 13

- **The pages last in a release** (accepted by the owner on 2026-12-30). Until then new pages talk to the old API for about 40 seconds. What to build is in Doc 12, Phase 13, "After Phase 13".

## Left by Phase 11

- Nobody is told when an import has ended, or that a customer has answered a question. Neither was in the plan of Phase 11 (ADR 0015).

## Decisions of the owner that still count

- No money is spent on models or embeddings during development. The free Qwen model through xKiro is for made-up data only, also on Railway.
- All agents are evaluated again with a paid model when the app is complete, before real customers use the chat. Until then the form stays the first way to report a problem.
- The provider of the model must stay exchangeable by settings.
- Customers write English, Urdu, and mostly Roman Urdu.
- A chat only for questions about manuals (scope `knowledge`) is built after the app is complete.
- PyMuPDF reads the PDFs (AGPL-3.0 or paid). Only the loader may import it, so that it can be replaced.
- The embedding model and the reranker run on our own machine.

## Open

- **Switches on GitHub that only the owner can turn on:** protection of `main` (CONTRIBUTING says that it is protected, but on 2026-12-29 it was not), secret scanning, and Dependabot alerts.
- **Before a server is used:** the list in Doc 12, Phase 10, "Open before a server is used".
- **The list of names in `guides/incident.md` is empty.** The owner fills it in before the first real customer.
- **The backups are on the disk of the server** until there is a copy in another place (after development). When that disk is lost, everything is lost.
- **Old data is only counted** until somebody switches the deletion on (`guides/delete-data.md`). On a server this belongs to the first setup.
- **Audit entries from before migration 0040 can have names and typed reasons,** and nobody can delete them for 36 months. So real customers must not come before it.
- A name in other words, or a person in a photo, is not found by a deletion on request.
- An organization that leaves cannot be deleted.
- **Nobody has tried a backup and a restore on Windows.** The owner can do it once with a throwaway database (README, "Backups").
- Nobody hears of an email that bounced (ADR 0015).
- **Nobody is told of an alert.** The state has to be asked (`fieldops state`, `/health/background`) until there is a check from outside, after development.
- One of several workers for the same queue can stop without being noticed.
- **Searches from Urdu questions** are weak when the model writes the search itself: 56 of 80 find the right page (ADR 0014).

- **Not tried, because there is no server:** a certificate from Let's Encrypt, the sign-in of the real Clerk behind our proxy (also the rule about scripts, which is only reported so far), a real email, and a restart of the whole computer.
- Whoever is root on the server, or may use Docker, can read and change everything, also the audit.

## Known traps in tests

- A new field in a log line needs a place in `LOG_FIELDS`, a new event a handler or a place in `WITHOUT_RECEIVER`, and a new alert a part in `guides/when-something-is-wrong.md`. Tests say so.
- **Tests of a release** (`tests/server/test_release.py`) make a repository of their own with versions. `v1.0.0` is the real version before (the newest tag, or `origin/main`), and `FIELDOPS_OLD` names another one. They need the whole history, so CI fetches it. The tests build on each other: run the file as a whole. The script never builds a tag twice, so both this file and the rehearsal first delete the images of versions (`v1...`).
- **The rehearsal** (`REHEARSAL=1 ... tests/server/test_rehearsal.py`) runs the commands of the guides at their real places. It is only for a computer to throw away, and refuses when there is a container or volume of the project `fieldops`, also that of development. In a cloud session: `docker compose down -v` first, and `infra/cloud/start.sh` afterwards.
- In `infra/server/fieldops`, a plain `wait` waits for ever during a release, because what writes the log runs until the end.
- **CI has Ubuntu 26.04, and a cloud session 24.04.** Bash 5.3 there gives Ctrl+C back to a program in `>( )` that was told to ignore it. What must not hear Ctrl+C in `infra/server/fieldops` gets a session of its own (`setsid`).
- Tests of the package (`-m server`) need root, and the ports 18080 and 18443. `KEEP_THE_SERVER=1` leaves the server there to look at. After `docker kill`, Docker does not start a container again, so these tests end the program itself.
- The package tests with the journal of Linux, as in CI, also run in a cloud session: copy `infra/server/journald.conf` to `/etc/systemd/journald.conf.d/fieldops.conf`, start `/usr/lib/systemd/systemd-journald` in the background, and set `FIELDOPS_LOG_DRIVER=journald`.
- Make everything older in a test only with `lock_timeout`, as in `house.py`. Otherwise a person can be the one who gives way, and gets an error.
- Tests of failures need Docker too. They use the number 9 on the Redis server (`HOUSE_REDIS_NUMBER`), and the load tool uses 10. When a run is stopped with force, its programs and its container `fieldops-house-…` stay.
- A new list needs a row in `test_statements.py`, and enough rows in `devtools/much_data.py` or in `MORE` there.
- `app/workers/connection.py` and `app/infrastructure/database/limited.py` use inner parts of kombu and psycopg. Look at them when one of the two gets a new version.
- Tests of backups need Docker, and fail without it. They use the numbers 11 and 12 on the Redis server.
- A regular job that can make emails needs `tells_people=True`, so that `restore finish` runs it first.
- `test_background_state` and scenario 16 of the proof look at a whole server, so they have databases of their own. Scenario 16 uses number 13 on the Redis server.
- The integration tests have no Redis (`db_settings`), so there are no limits for one person. `test_limits` uses the real one. The end-to-end tests have very high limits (`try_it --fresh`).
- A new table or column with text needs a place in `app/domain/retention/data.py` and in Doc 03 §12. A column with words of people must also be emptied: `test_no_word_of_a_complaint_is_forgotten` finds it.
- Tests that delete old data need a database of their own (`tests/integration/old_data.py`): the deletion looks at all organizations.
- What a person typed as the reason of an audit entry is in `audit_reasons` (`typed_reason` in `world.py`).
- Audit entries cannot be changed or deleted in a test either. Use `SET LOCAL session_replication_role = replica` first, as in `test_demo_seed`.
- A new endpoint needs a row in `test_access_matrix`, a new use case an audit entry or a reason in `test_audit_coverage`.
- The test that the process cannot look into its worker is skipped as root, so also in a cloud session. CI runs it.
- Events of one transaction have the same `created_at`, so do not order by it.
- `app/infrastructure` may not import `langgraph`, except `checkpointing/factory.py` (`test_architecture`).
- Celery tasks stay `shared=False`. Otherwise a test can run jobs with the developer's `.env`.
- `FakeChatModel` only streams.
- The test world has a released `WorkflowLease` with token 1, so tests of leases start at 2.
- The test world has a pending `ComplaintCreated`. Tests of jobs pass `workflow_events=frozenset()`.
- An end-to-end test that starts a job ends with `others.cancel(id)`, or the demo technician reaches the job limit.
- The end-to-end tests wait 5 seconds for things. On a busy machine they can fail: repeat them alone before judging.
- Never run tests inside the PostgreSQL container. Use a second container with `--init`.
- `test_closing` counts all due complaints, so it can fail in a big run and pass alone.
- "The workflow did not finish its step" during setup can mean that the machine is too busy.
