# Project status

Where the project stands, for whoever continues it. Update it at the end of each part. Keep it short: the design is in Documents 01 to 12, decisions are in the ADRs, and history is in the changelog.

Last update: 2026-12-27

## Now

- Phases 0 to 10 are complete and merged to `main` (6a718fe).
- **Phase 11** (evidence, reports, notifications) is under way. The plan with parts A to E is accepted (ADR 0015, Doc 12). Part A (virus scan for files), Part B (completion report for the customer) and Part C (notifications in the app) are merged. Part D, email, retries and reminders, is built on `feat/p11d-email`.
- **Next: Part E**, the proof and the exit check of the phase, from the newest `main` after Part D is merged.
- Next free numbers: migration `0036`, ADR `0016`, changelog revision `2.50`.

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
| 11 | Evidence, reports, notifications (under way) | ADR 0015 |

## Left for Phase 11 by earlier phases

- The proof and the exit check (Part E). Emails were only tested with a fake provider: one real email to the owner is still to be sent.
- Nobody is told when an import has ended, or that a customer has answered a question. Neither is in the plan of Phase 11 (ADR 0015).

## Decisions of the owner that still count

- No money is spent on models or embeddings during development. The free Qwen model through xKiro is for made-up data only.
- All agents are evaluated again with a paid model when the app is complete, before real customers use the chat. Until then the form stays the first way to report a problem.
- The provider of the model must stay exchangeable by settings.
- Customers write English, Urdu, and mostly Roman Urdu.
- A chat only for questions about manuals (scope `knowledge`) is built after the app is complete.
- PyMuPDF reads the PDFs (AGPL-3.0 or paid). Only the loader may import it, so that it can be replaced.
- The embedding model and the reranker run on our own machine.

## Open

- **No licence file.** One that fits the AGPL-3.0 of PyMuPDF is needed before others use the app over a network.
- **Before a server is used:** the list in Doc 12, Phase 10, "Open before a server is used".
- **A server needs a virus scanner (ClamAV).** Without one, every PDF of customers and technicians stays closed there, and no document can be published (ADR 0015).
- **Emails need an account at Resend and a verified domain** before a server is used. Nobody hears of an email that bounced (ADR 0015).
- **Searches from Urdu questions** are weak when the model writes the search itself: 56 of 80 find the right page (ADR 0014).

## Known traps in tests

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
