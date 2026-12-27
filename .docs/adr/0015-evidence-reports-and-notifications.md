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

### Part B as built

29. **The preview needs nothing new in the database.** It is made when the admin opens the review, and the report is
    saved in the transaction that accepts it. So there are no forgotten drafts, an accepted report always has its
    report for the customer, and the workflow graph did not change (`lifecycle-1`).
30. **Lines are chosen by their place**, not by their text, because the same line can be there twice. The technician's
    report never changes, so a place always means the same line. At least one line of the work stays visible.
31. **Without choices, the customer reads the work and the parts.** This is what an acceptance in the chat does. The
    card says so, and that the page of the review can do more.
32. **Only files of technicians, of this job, that can be opened now**, are offered to be shared. Customers have their
    own files anyway. A PDF that waits for its scan can be shared only after it.
33. **The customer sees the report, and can open the shared files, when the job is finished**, a moment after the
    acceptance. Both rules are in the database query of the repository, so no use case can forget them.
34. **Equipment and reference are copied into the report**, so it stays right when the equipment is changed later.
    The date comes from the job.
35. **One report for each finished job.** After a reopening there are two, the newest first. A second visit does not
    take the first report away, because it was true then.
36. **Jobs that were finished before have no report.** Nobody chose what their customers may read.
37. **The audit says who shared what:** `report.accepted` has the ID of the report, the chosen lines by place, and the
    shared files. Opening a report or a file is not recorded, as for all other data; Phase 12 looks at this again
    (Doc 12, task 7).
38. **Technicians have no access to it.** They have their own report, and lose access to a job that is taken away.
39. **The Customer Agent does not read the report yet.** In the chat it still says only that the work is done. New
    tools for the agents are not a part of this phase.

### Part C as built

40. **The change writes the notification itself**, in the few functions that every change goes through (Doc 02 §2.30). A
    new way to change a complaint cannot forget it. No event got a second consumer, and there is no new event.
41. **A notification has no text**, only a type and the IDs of what it is about. The words are in one file of the app.
    So they can be translated later, and nothing internal can get into them by mistake.
42. **"Only once" is a rule of the database:** one person, one type, one record that caused it (a change of the status,
    a review, a question, an assignment, a blocker). Whatever is repeated, the second one is left out.
43. **Nobody hears of their own action, but a step of the workflow is nobody's action.** An admin who approves a
    complaint is told a moment later to choose a technician, and a technician whose report is incomplete is told what
    happened. Both have to act.
44. **A notification belongs to a role.** Who loses the role, or leaves the customer account, no longer sees it.
45. **A technician who lost the job keeps the message without a link.** Doc 04 closes the job for them, so a link would
    only lead to "not found".
46. **A click opens the page of the complaint, job or review, and not the chat** as Doc 08 had planned. The pages work
    also while nobody answers in the chat, and have a button to it.
47. **One list and one number for all roles of a person.** The role is written on each one. Otherwise an admin who is
    also a customer would miss half of them.
48. **"Mark all as read" names the newest one on the screen.** What arrives in the meantime stays unread.
49. **90 days is a constant and no setting.** Read or not makes no difference.
50. **Nothing for what happened before the migration.** The lists of open work already show it.

What nobody is told, because it is not in the table of the plan: that a customer has answered a question (the review
comes back to the list of the admins), that a complaint was cancelled (admins), and that an import has ended.

### Part D as built

51. **An email is a row of its own that points to its notification** (`notification_emails`, migration 0035). It is saved
    in the transaction of the change, with the event `EmailRequested`, which has one consumer. So a change that is rolled
    back sends nothing, and an email that fails changes nothing in the app. The row has neither the address nor the text.
52. **The row is written also while `EMAIL_SENDER` is `off`.** The worker then notes that nothing was sent. Otherwise
    everything that waited would go out on the day when somebody switches it on.
53. **Everything is checked again when it is sent:** the person is active and still has the role, the customer account or
    the job, the switch is on, the address is allowed, and the news is still true. If not, the email is `skipped`, with
    the reason. This is no error, so admins do not see it. An email about a new job is also skipped when the technician
    has started already.
54. **One key for all attempts.** Resend sends only one email for the same `Idempotency-Key`. So an attempt without a clear
    answer, such as a timeout, is safely repeated with the same key. That it may have been sent is saved *before* the
    provider is asked, because the process can die at any moment.
55. **After 23 hours without a clear answer nobody tries again by themselves**, because Resend forgets a key after 24. The
    email is `failed`, and an admin decides. "Send again" keeps the key while it works, and takes a new one afterwards.
56. **Temporary errors:** 8 attempts with growing waits, from 30 seconds to 30 minutes, as with invitations. A 429 waits
    as long as the provider says and does not count. Every other refusal is `failed` at once. That includes a wrong key
    or a domain that is not verified: an admin sees it and sends the email again when it was put right.
57. **What has waited for 3 days is not sent any more**, for example because no worker was running. Old news confuses.
58. **Addresses:** a list in `EMAIL_ONLY_TO` always counts, also on a server. Without a list, a development computer sends
    to nobody, and a server to everybody. Addresses of example.com, .org and .net never get an email, so the people of the
    demo data are safe.
59. **One switch for a person, on the profile page**, for all their roles and organizations. The person has one address.
    Invitations are not meant: they come from Clerk.
60. **The reminder is a notification too**, so it is in the app for all contacts and goes by email to the one who reported
    the problem. The question itself remembers that somebody was reminded, so there is never a second one. Without a
    running clock it comes later, but not after the day on which the complaint closes.
61. **Questions from before the migration get their one reminder too**, if they are still open. No other old news is sent.
62. **Admins find failed emails in the setup**, under "Failed emails", and the setup home warns under "Worth a look". They
    see for whom it was, about which complaint, what kind of news, and the problem in plain words. They never see the
    text, the address, the key or the words of the provider.
63. **The email about a safety risk does not say so.** It says "A new complaint needs your attention now". Whether there is
    a safety risk says something about the problem, and decision 14 forbids that.
64. **The link of an email survives the sign-in.** Before, the app forgot which page somebody wanted to open.
65. **"Sent" means that the provider has accepted it.** Nobody tells us whether it arrived (decision 17).

**Confirmed on 2026-12-27** (ADR 0016, decision 18), except whether an error is remembered for a key. **Before that:** the documentation of Resend could not be opened where this was built. The request, the header
`Idempotency-Key` and `Retry-After` were read from its official Python package. The 24 hours for which a key works, the
name of the error for a request that is still being sent, and whether an error is remembered for a key are not
confirmed. Compare them with the documentation before the first real email.

### Part E as built

66. **Emails are proven with real processes**, as the workflow was in Phase 7. A worker is killed before and after the
    provider has the email, the provider is silent or down, and Redis is away. The person gets one email each time. The app
    needed no correction.
67. **The stand-in for the provider is a small HTTP server in the test**, and the workers use the client of the app. So
    timeouts and lost connections are real. A test with a new key for each attempt was tried once by hand: it sends two
    emails, and the proof fails. So it does look at the right thing.
68. **One test follows a complaint the whole way** over HTTP, with the photo, the PDF, the report for the customer, the
    notifications and the emails.
69. **Phase 11 is complete without a real email.** The code does not change with it, so the phase does not wait for it. It
    stands under "Not shown" in Doc 12.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Scan during the upload | No new state | Defender takes seconds, and the upload fails without a scanner | A person would lose the file because of our server |
| Scan photos too | One rule for all | The stored picture is our own; without a scanner no photo could be seen | Costs much and protects little |
| Hide a file until it was scanned | Simple | Looks like a lost file, and people send it again | Decision 21 |
| Save a draft of the report and approve it later | The report exists before the decision | A second state that can get stuck, and a change of the graph | Decision 29 |
| A model writes the report | Nicer sentences | Costs money, and can say what nobody did | Decision 4 |
| A PDF file made by the server | The same on every computer | A new package, fonts for Urdu, and another file to protect | Decision 9 |
| Notifications as a second consumer of the events | Nothing in the use cases | Breaks decision 30 of ADR 0011, and a delay between the change and the message | Decision 11 |
| Save the text of a notification | Simple to show | Not translatable, and a place where internal words could leak | Decision 41 |
| A setting for each kind of email | More choice | Many switches that nobody understands | Decision 59 |
| Check at the provider whether an email was sent | A clear answer | Needs a key that can read all emails | Decision 54 |
| Give up after some attempts | No endless attempts | Somebody has to start it again by hand | One attempt in 6 hours costs nothing |

## Consequences

- **Positive:** everybody sees in the app that something waits for them, exactly when it was saved. Nobody can open a PDF of a stranger that no scanner has passed, and no complaint waits for it. The customer
  can read, print and keep what was done, and cannot see what is internal.
- **Negative / risks:** with `MALWARE_SCANNER=off` (the default) every PDF stays closed. **A server needs ClamAV before
  customers can send PDFs there.** The worker on `ingestion` is now needed for them too. An admin who shares a line by
  mistake cannot take it back.
- **Follow-up work:** ClamAV; a cloud store and how long files are kept (Doc 03 §15).

## Documents updated

- Doc 03 §4.10, §15 — states, columns, what is still open.
- Doc 08 §8, §13.2, §13.3 — the job and the regular job.
- Doc 09 §12.4 — `state`, `refusal`, `FILE_NOT_READY`.
- Doc 10 §12 — what the screen says.
- Doc 11 §9.4 — the virus scan.
- Doc 12 Phase 4.5, Phase 11 — the parts, and what is closed.
- `00_changelog.md` — revision 2.46.

For Part B:

- Doc 02 §2.29 — the use cases.
- Doc 03 §4.11 — the table as it is built.
- Doc 04 §7 — who reads a report and a shared file.
- Doc 09 §10.2a, §11.2, §11.4, §12.4 — the report, the choices, and the shared files.
- Doc 10 §6.2, §6.5 — the preview, "What we did", and the page for printing.
- Doc 11 §9.4 — visibility and audit.
- Doc 12 Phase 11 — Part B is built.
- `00_changelog.md` — revision 2.47.

For Part C:

- Doc 02 §2.30 — the use cases.
- Doc 03 §4.13 — the table as it is built.
- Doc 04 §6, §7 — the permission, and who sees what.
- Doc 08 §14 — who hears of what, and the regular job.
- Doc 09 §28 — the four endpoints.
- Doc 10 §6, §7.6 — the bell, the list, and what a click opens.
- Doc 11 §6.8, §17.2 — no text, and how long they are kept.
- Doc 12 Phase 11 — Part C is built.
- `00_changelog.md` — revision 2.48.

For Part D:

- Doc 02 §2.30 — the use cases.
- Doc 03 §4.13, §4.17, §13 — the new table, the switch, and the reminders.
- Doc 04 §6 — the permission of the scheduler.
- Doc 08 §14, §14.1, §14.3, §14.4, §15 — who gets an email, sending, and reminders.
- Doc 09 §26.7, §28 — the switch, the reminder in the list, and the failed emails.
- Doc 10 §6, §6.3, §6.4 — the switch, the page of failed emails, and the way back after signing in.
- Doc 11 §6.8 — what an email never has.
- Doc 12 Phase 11 — Part D is built.
- `README.md` — the settings, and how to try it.
- `00_changelog.md` — revision 2.49.

For Part E:

- Doc 08 §14.4 — what is proven.
- Doc 12 Phase 11 — the exit check.
- `00_changelog.md` — revision 2.50.
