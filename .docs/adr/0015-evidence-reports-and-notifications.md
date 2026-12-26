# ADR 0015 — Evidence, reports and notifications

- **Status:** Accepted (2026-12-26)
- **Date:** 2026-12-26
- **Deciders:** Project owner
- **Related docs:** Doc 03 §4.10 to §4.13; Doc 08 §13.2, §13.3, §14; Doc 09 §12.4; Doc 10 §12; Doc 11 §9.4; Doc 12
  Phase 11; ADR 0008, ADR 0009, ADR 0011, ADR 0014

## Context

After Phase 10 a complaint goes the whole way, but three things are missing: files of customers and technicians are
not scanned for viruses, the customer cannot read what was done, and nobody is told that something waits for them.

The phase is built in five parts:

- **A.** The virus scan for files of complaints and jobs.
- **B.** The completion report for the customer.
- **C.** Notifications in the app.
- **D.** Email, retries and reminders.
- **E.** The proof and the check of the exit criteria.

The owner accepted the plan with its defaults on 2026-12-26. Each decision names the part that builds it. The parts B
to E may still change details; their results are added here.

## Decision

### Accepted recommendations

1. **PDFs are scanned, photos are not.** The original of a photo is never stored, only a picture that the server has
   written anew. A PDF is stored as it was sent. (A)
2. **A PDF without a clear answer of the scanner is never opened.** The complaint, note, answer or report that it
   belongs to is saved anyway. (A)
3. **Local storage stays for now.** A cloud store is chosen before a server is used. There are no signed links: the
   API checks the access for every download (ADR 0008). (A)
4. **The report is built with fixed rules and without a model.** The words of the technician are copied unchanged. (B)
5. **The admin approves the report by accepting the technician's report**, with a preview on the same page. The
   customer sees it when the job is finished. (B)
6. **The customer always sees** the reference, the equipment, the finish date, "fixed", the work done and the parts. (B)
7. **The admin can add** observations and single photos or files, which are off at first, also when the report is
   accepted in the chat. A line can be hidden and not rewritten. (B)
8. **Always internal:** the technician's name and notes, measurements from the job log, blockers, comments of admins,
   the priority, the investigation and earlier versions. (B)
9. **A page for printing and no PDF file.** The browser saves it as a PDF, also with Urdu letters. (B)
10. **A saved report never changes** and keeps the IDs of its sources. (B)
11. **Decision 30 of ADR 0011 stays:** each event has one consumer. A notification is written in the transaction of the
    change, as the cards of the chat are, and each email gets an event of its own. (C, D)
12. **Who hears of what** is one table in the plan: customers by email when they have to act or when it is over,
    technicians when a job comes, goes or comes back, admins only for a complaint with a safety risk. (C, D)
13. **All active contacts of the customer** see a notification in the app. The email goes only to the person who
    reported the problem. (C, D)
14. **An email has only the reference, one sentence and a link.** No problem text, names or addresses. (D)
15. **Resend is the provider**, called with `httpx`. It stays exchangeable by a setting. (D)
16. **Emails are off by default** (`EMAIL_SENDER`). In development they go only to the addresses in `EMAIL_ONLY_TO`,
    and never to `example.com`. (D)
17. **Not in this phase:** push messages, badges in the list of chats, and reports about bounced emails.
18. **One reminder after 3 days** for an open question to a customer. (D)
19. **English texts** that can be translated later. (C, D)

### Part A as built

20. **Two new states.** `checking` is a PDF that waits for its scan. `refused` is one that did not pass, with `virus` or
    `file_missing` as the reason. `rejected` keeps its old meaning: the cleanup is deleting the row.
21. **People see both states in the list**, with a sentence that explains them. Only the content is closed
    (`409 FILE_NOT_READY`). Otherwise a customer would think that the file was lost.
22. **A form may use a file that is still being checked.** If the scan refuses it later, the words stay and the list
    says what happened to the file. A draft that was refused before is refused by the form too.
23. **The content of a refused file is deleted**, in the same transaction that saves the state. If deleting fails,
    nothing is saved, and the file is checked again. Its row stays.
24. **No claim, unlike a document.** A scan changes nothing before its end, so two at once do no harm. Only the first
    saves its result.
25. **A scan that did not work is tried again** after 30 minutes, and then each time after twice as long, up to 6 hours.
    The number is saved before the scan, so a file that kills its worker does not come back at once. It never becomes
    "good" and never "refused" by itself.
26. **The job runs on the queue `ingestion`**, which already opens files of strangers and has the scanner. A long manual
    can hold up a scan, because this worker does one job at a time. This is measured before a server is used.
27. **One scanner for both.** The interface moved out of the code of the knowledge base (`application/scanning.py`,
    `infrastructure/scanners.py`). The setting is still `MALWARE_SCANNER`.
28. **PDFs from before are checked too.** The migration sets them to `checking`, and the regular job asks for them.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Scan during the upload | No new state | Defender takes seconds, and the upload fails without a scanner | A person would lose the file because of our server |
| Scan photos too | One rule for all | The stored picture is our own; without a scanner no photo could be seen | Costs much and protects little |
| Hide a file until it was scanned | Simple | Looks like a lost file, and people send it again | Decision 21 |
| Give up after some attempts | No endless attempts | Somebody has to start it again by hand | One attempt in 6 hours costs nothing |

## Consequences

- **Positive:** nobody can open a PDF of a stranger that no scanner has passed, and no complaint waits for it.
- **Negative / risks:** with `MALWARE_SCANNER=off` (the default) every PDF stays closed. **A server needs ClamAV before
  customers can send PDFs there.** The worker on `ingestion` is now needed for them too.
- **Follow-up work:** ClamAV; a cloud store and how long files are kept (Doc 03 §15).

## Documents updated

- Doc 03 §4.10, §15 — states, columns, what is still open.
- Doc 08 §8, §13.2, §13.3 — the job and the regular job.
- Doc 09 §12.4 — `state`, `refusal`, `FILE_NOT_READY`.
- Doc 10 §12 — what the screen says.
- Doc 11 §9.4 — the virus scan.
- Doc 12 Phase 4.5, Phase 11 — the parts, and what is closed.
- `00_changelog.md` — revision 2.46.
