# ADR 0013 — Technician Agent and execution experience decisions

- **Status:** Accepted (2026-12-23)
- **Date:** 2026-12-23
- **Deciders:** Project owner
- **Related docs:** Doc 03 §4.8 to §4.16; Doc 05 §5.3, §5.6, §8.1; Doc 07 §10.6; Doc 09 §12, §15, §25.2;
  Doc 10 §6.3, §11; Doc 11 §21; Doc 12 Phase 9; ADR 0010, ADR 0011, ADR 0012

## Context

Phase 9 gives technicians an assistant, and completes what they record during the work. It reuses the runtime
of the other two agents: one factory, `run_tool`, the limits, exact quotes, and the cards that a person confirms.
Most of the screens exist since Phase 4.

The phase is built in four parts:

- **A.** The technician's conversations and the tools that read, with the schedule and the search for knowledge.
- **B.** Blockers and parts, and recording observations, measurements and parts in the chat.
- **C.** Cards: a blocker, photos and files, the answer to a question, and the report.
- **D.** The evaluation, and the check of the exit criteria.

The owner accepted the plan, its 12 recommendations and the defaults for its six questions on 2026-12-23. Each
decision names the part that builds it.

## Decision

### Accepted recommendations

1. **Four parts**, each with its own branch and pull request.
2. **Observations, measurements and parts are saved at once, word for word;** the other tools that write prepare
   a card. (B, C)
3. **A blocker is its own record and no new status of the job**, so the lifecycle graph stays as it is. (B)
4. **A blocker can be reported from "assigned" on.** The technician ends it; a release, a complete report or a
   cancellation ends it too. (B)
5. **No outbox event for blockers yet.** Admins see them in lists; notifications follow in Phase 11. (B)
6. **Parts are free text**, as in the report. There is no parts catalog and no stock. (B)
7. **Starting work stays a button** on the page of the job. The agent points to it. (A)
8. **A chat about a job writes only to this job.** In a general chat the job must be named, unless only one is
   under way. (B, C)
9. **While a question about the report is open, only its answer can be sent**, and otherwise only the report. (C)
10. **`get_my_pending_jobs`, `get_my_completed_jobs` and `get_my_overdue_jobs` are not built.** A filter of
    `get_my_work_orders` covers the first two, and there are no deadlines for the third. (A)
11. **Names of customers, contact details and the address of the site do not go to the model.** The agent points
    to the page of the job. (A)
12. **The token limits stay**, and there are no real model calls in Phase 9 without the owner.

### Defaults for the open questions

13. **Observations, measurements and parts need no card.** (B)
14. **The agent does not reword the report:** only the technician's words. (C)
15. **No repair advice from the model's own knowledge before Phase 10:** only the records of the job and general
    safety advice. (A)
16. **No planning of times in this phase.** The schedule shows work hours, time off, and a planned time if a job
    has one. Nothing in the app sets one today. (A)
17. **Earlier repairs of the same equipment by colleagues are not shown.** `get_equipment_history` and
    `get_work_order_history` are not built. (A)
18. **A report needs no photo.** What a report must have stays as it is (Doc 03 §4.12). (C)

### Decisions made while building Part A

19. **Tools name a job by its reference** (`job: "WO-12"`), never by an ID. `ListAssignedWorkOrders` finds it among
    the technician's own jobs, so the job of a colleague, a released job, and one of another organization give the
    same `NOT_FOUND` as one that does not exist.
20. **Before every answer** the app looks up the job of a job chat, or the open jobs in a general chat, and the
    jobs named in the message, at most three.
21. **`GetMySchedule`** takes the technician from the signed-in person. `GET /technician/schedule` calls it too.
    The kind and the note of a time off are not in it, because they are private and nobody needs them there.
22. **The investigation is now part of the job** (`GetWorkOrder`, Doc 09 §12.2). The technician's page and the
    agent show it only when it has findings, and as advice: without findings it repeats the facts of the job.
23. **"Knowledge unavailable" is its own answer.** A search result has `available`. Until Phase 10 the stub says
    `false`, with a note, and that is a successful call: an error would use up the two tries that an answer has. The
    investigation agent gets the same result. After Phase 10, `true` with no results means "nothing found".
24. **At most 5 searches in one answer** (`AgentTool.at_most`), and each excerpt has an `evidence_id` that is valid in
    this answer. The scope (organization, job, equipment model) comes from the backend.
25. **When a tool fails, the model is told what this role can do instead:** the page of the job, the pages of the app,
    or the page of the complaint and the form. Before, admins were sent to the customer's form.
26. **A measured value goes to the model as text**, digit by digit as it was written.

### Decisions made while building Part B

27. **A blocker has a reason from a short list and a text** (at most 1,000 characters): `part_missing`,
    `tool_missing`, `no_access`, `not_safe`, `help_needed`, `other`. Both are required: the reason is for lists, the
    text says what to do. The row stays after the end, with who ended it and how (`by_technician`, `released`,
    `reported`, `cancelled`). At most one is open for a job, in the use case and in the database.
28. **A blocker takes nothing away.** The technician can still start, write things down and send the report. It does
    not change the version of the job. Only a complete report ends it, also when the answer to a question completes
    it; an incomplete one does not.
29. **The technician ends the blocker that they see**, by its ID, so an old screen never ends a newer one.
30. **Admins see it, and cannot end it.** It is on the job, on each complaint in the lists of the operations, and a
    reason of its own in "blocked" (`technician_blocked`). An admin acts on the cause, or releases the job.
31. **The audit log has the reason and not the text**, as with updates: a text can be about people.
32. **What was written down becomes the start of the report** (`report_start`, `GetCompletionReadiness`): the last
    report, and then what is newer. Work done, things seen, measurements and parts go to their fields word for word,
    one line for each entry. A note does not. Nothing twice, except parts. The outcome is never filled in from an
    update: only a person says that it is fixed. The technician reads the form and sends it, and `SubmitCompletion` checks
    it as before.
33. **The backend finds the words, not the model.** `SaveQuotedWork` saves the part of the technician's message that
    the model points to, as the technician wrote it. An answer of the agent, a result of a tool, or a translation is
    not in the messages of the technician, so an order hidden in them cannot be saved.
34. **The number of a measurement is read from the text**, directly before its unit. "2.5" is not in "12.5" or "2-5",
    and "m" is not in "mm" or "m/s". "2,5" is 2.5, and "2.50" keeps its last digit. A comma that can also stand for
    thousands ("1,200 rpm") is refused, and the technician is asked to write it without the comma. Nothing is converted.
35. **The same words are saved once.** A retry, or a second call for the same place in a message, makes no second
    entry. The same part in a later message is a new one.
36. **A message that names another job is not saved on this one**, whatever the model says. If the technician
    describes a job in a general chat without its reference ("the pump at the hotel"), the model may choose it from
    their own jobs; the answer names the job that was written to.
37. **Several parts can be in one call**, one on each line. All lines are checked before the first is saved. Each
    part is saved in its own transaction, so a failure between two parts keeps the first; the next try adds only the
    rest.
38. **The agent cannot report a blocker yet.** `technician-2` sends the technician to the button "I cannot go on",
    and says that a saved entry does not tell the team that they are stuck. The card follows in Part C.
39. **The words of the technician reach the Admin Agent** (the blocker). They are one value in a tool result,
    never a part of the rules. `admin-3` has the rule for such texts already, so its version stays.
40. **Going back from migration 0027** deletes the blockers and keeps the parts as notes.

### Decisions made while building Part C

41. **Three new kinds of card** (`report_blocker`, `add_files`, `submit_completion`), and the answer to a question
    about the report is the old kind `answer_question` with a job. `prepared_actions.work_order_id` is new: the three
    kinds must have it, and only a technician's cards can. The `version` of such a card is the job's.
42. **The click runs the use case of the page in the transaction of the card**: `ReportBlocker.report_in`,
    `SubmitCompletion.submit_in` (both split off, and `execute` calls them too) and `submit_answer`. So permission,
    state, version, audit and outbox are the same. The answer is marked `chat_tool`.
43. **A card remembers from what it was made** (`basis`): the assignment, how many entries can be in a report, and how
    many reports there are. A new entry does not change the version of a job, so without this a click could send a
    report that leaves out what was written down a minute ago. A report or an answer whose basis has changed has
    ended (`job_changed`, `reported_elsewhere`), and the technician asks for a new one. A blocker and files depend only
    on the assignment. The same technician who gets a released job again starts anew.
44. **Whether it is fixed needs the technician's words.** The model says `fixed` and points to the words
    (`fixed_words`), and the backend finds them in a message that the technician wrote after the work on the job had
    started. A question ("Is it fixed?") is refused. The backend does not understand the sentence: whether "chal raha
    hai" means fixed is the model's reading. So the card shows the answer, and below it the whole sentence ("You
    wrote: …"), also when the model pointed to only a part of it and left out a "not". The technician decides.
45. **The outcome of the last report is not taken over** into a new one. It is a new statement each time. The rest of
    the last report is, as in the form.
46. **The card shows the whole report**, not only what is new, and it is saved exactly like that. What is written down
    already is not added twice. If something is missing, there is no card: the tool says what to ask for, in the words
    of the form.
47. **An answer has only what was asked**, and only what is different from the report. In a list the new entries follow
    the old ones, because an answer takes the place of its field. A wrong entry is changed on the page of the job,
    where the whole report is.
48. **Files: the card opens the dialog of the job page** (`AddFilesDialog`). It saves each file at once with
    `POST /work-orders/{id}/files`, which checks the job. When it closes and something was added, the app confirms the
    card. This click changes nothing: it says `done` if this technician has added a file to the job since the card was
    made, and otherwise answers `VALIDATION_FAILED` and leaves the card open. The card then shows the names. The model
    gets no name, number or ID of a file. If the page is closed between the last file and the click, the file is saved
    and the card runs out after a day.
49. **A card about a blocker is possible before the work starts**, as on the page. The other three need work that is under
    way. The agent must choose the reason; the text is the technician's.
50. **A job that is not theirs any more shows nothing**: the card says "You cannot see this any more."
51. **Going back from migration 0028** deletes every card with a job, and the messages that show them. Blockers,
    files and reports that a click has sent stay.

## Consequences

- With `CHAT_RESPONDER=agent`, technicians have the chat too (`me.chat_areas`).
- A new status of a job, type of update, or question to technicians needs words for the agent; a test fails without
  them.
- Phase 10 gives `AgentResponder` the real retrieval, and nothing else in the agent changes.

## Real model calls

| Date | Part | Model | Calls | Tokens | Why |
|---|---|---|---|---|---|
| — | — | — | 0 | 0 | — |

## Not done yet

- The evaluation (Part D). The rules `technician-1` to `technician-3` were never tried with a real model, so
  nobody knows yet how often it reads "fixed" where the technician did not mean it (decision 44).
- Starting work, and ending a blocker, in the chat. Both have a button on the page of the job.
- Removing or changing an entry of a report in the chat.
