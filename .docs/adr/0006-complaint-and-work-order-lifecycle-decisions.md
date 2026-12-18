# ADR 0006 — Complaint and work-order lifecycle decisions

- **Status:** Accepted (2026-12-13)
- **Date:** 2026-12-13
- **Deciders:** Project owner
- **Related docs:** Doc 02 §2.5, §2.29, §2.30; Doc 03 §4.6, §4.7, §4.12, §4.16–§4.18; Doc 04 §6; Doc 06 §5.2; Doc 09 §11–§13, §26, §27; Doc 12 Phases 3, 4, 7; ADR 0003, ADR 0004, ADR 0005

## Context

Phase 3 builds the whole life of a complaint without any AI. Some values were never defined (severity, priority), the
documents did not say how a job is taken away from a technician, and several details differed between documents or were
missing.

Phase 3 is built in four parts: A (setup data), B (intake and review), C (the work), D (closing the loop). Each decision
below names the part that builds it, unless it is about all of them.

## Decision

### Values and rules of the business

1. **Severity** is what the customer reports: `safety_risk`, `not_working`, `partly_working`, `minor`. It is optional,
   and an admin can correct it at review. **Priority** is what the admin decides: `low`, `normal`, `high`, `urgent`,
   starting at `normal`. Severity never sets the priority. Pending complaint reviews show `safety_risk` first, then the
   oldest. There is no category, because the asset type already says what kind of equipment it is. (B)
2. **A completion is complete** with at least one "work performed" entry, at least one "observation" entry, and an
   `outcome`: `fixed`, or `not_fixed` with an explanation. Parts are optional. (C)
3. **An admin reviews every report.** The admin reviews the `completion_submissions` row itself. Generated
   `completion_reports` come on top of it in Phase 11 (moved from Phase 7 by ADR 0011). A report with `not_fixed` cannot be accepted: the admin requests
   changes, and the technician continues, or releases the technician. (C)
4. **An admin can release a technician** (`ReleaseAssignment`) from `assigned`, `in_progress`, and
   `awaiting_completion_details`, and from `pending_report_review` only when the report says `not_fixed`. (C)
   - A reason is required and audited.
   - The assignment becomes `cancelled`, the work order goes back to `created`, and the complaint goes back to
     `investigation_in_progress`.
   - Open questions to the released technician and a pending report review are cancelled.
   - Work updates stay, and the next technician sees them. The released technician loses access at once.
   - A pending cancellation request stays open.
5. **`RejectAssignment` and `ReleaseAssignment` write an outbox event,** so that the workflow prepares a new assignment
   review. Otherwise the complaint would stay in `investigation_in_progress` forever. (C)
6. **Seven days to confirm, fourteen days to reopen.** (D)
7. **A customer's "not fixed" that an admin rejects** completes the complaint with `closed_by = admin`. It cannot be
   reopened, only followed up, because no admin decision should be reopened by asking again. (D)
8. **When finished work cancels a customer's cancellation request,** the request keeps the reason, so the customer can
   read later why it was not decided. (C, D)

### Setup data and eligibility (A)

9. **One upsert for screens, import, and seed.** A record is found by its ID or by its natural key. `create_only` and
   `expected_version` protect screens. Saving the same values again writes nothing. Codes never change.
10. **Adding a technician or contact adds the person as `invited`** and sends nothing. An existing person is reused
    without saying so. Their name and phone are only changed before their first sign-in and while no other organization
    knows them; otherwise the result has the warning `person_details_kept`. The email address is never changed, because
    it decides who can sign in.
11. **`DeactivateTechnician` changes the technician profile only.** The sign-in is switched off with the membership
    (ADR 0005).
12. **Every technician gets an answer, not only the eligible ones.** The eligibility function returns each technician
    with all reasons against them. `GET /reviews/{review_id}` returns both lists for an assignment review, so an admin
    sees them before choosing, also when nobody is eligible. (Function in A, endpoint in C.)
13. **A job without required skills gets the warning `no_required_skills`,** because almost everyone then looks
    suitable. The assignment review shows it.
14. **With a time window, only the window is checked** against work hours and time off. Without one, "now" is checked for
    time off. A skill must be valid until the last day of the job, on the technician's own calendar.
15. **A night shift is two rows,** before and after midnight. An end time of `00:00` means midnight at the end of the
    day. The rules join rows that touch.
16. **Time off is cancelled, never deleted.** `DELETE` in Doc 09 §26.3 sets `cancelled_at`.
17. **Every asset has a type.** Assets that existed before the rule get the type `UNSPECIFIED`.

### How it is built

18. **One transition policy** holds every status change: from, to, who, and which use case (Doc 03 §4.6). Everything
    else is refused. The whole policy is built and tested in Part B.
19. **Every status change locks the complaint row first,** before any other row. Races then have one clear winner, and
    deadlocks are ruled out.
20. **Customer actions check the account,** not only whether the complaint is visible. An admin who is also a customer
    can see every complaint, but cannot confirm or cancel for another customer's account.
21. **The account of a complaint** is the asset's account. Without an asset, the request may name an account, and the
    caller must be a member of it. Any member of the account may answer its information requests.
22. **A stand-in workflow** does the steps of the AI workflow until Phase 7. It reacts to outbox events and calls the
    same use cases Phase 7 will call, as a workflow actor with only the permissions it needs. Two permissions belong to
    no person: `lifecycle:advance` and `complaint:auto_close`. Admins get `complaint:update`.
23. **The stub dispatcher** is the command `dispatch-outbox`. It claims events with `FOR UPDATE SKIP LOCKED`, so two
    copies never take the same event, and every handler can run twice without a second effect. Automatic closing is the
    command `close-unconfirmed`.
24. **An assignment review needs a work order, not a technician,** because it also exists when nobody is eligible.
    `ApproveAssignment` creates the assignment directly as `approved`. ADR 0011 keeps this in Phase 7: there are no
    `proposed` assignments, the recommendation holds the ranked list, and the retry cap counts rejected reviews.
25. **`FinalizeWorkOrder` also creates the "Is it fixed?" request,** in one transaction. A crash between two steps would
    leave the complaint open forever.
26. **Information requests point to their source with real foreign keys,** as ADR 0004 does for approval subjects.
    Complaint and work-order references (`FO-1`, `WO-1`) come from one locked counter per organization.
27. **An admin may review their own complaint.** It is audited.
28. **Uploads wait for a storage provider.** Requests accept `evidence_ids` and check them, but the list is always empty
    in Phase 3.
29. **Endpoints follow Doc 12 §10.2:** setup APIs (Doc 09 §26) in Phase 4.5 and the confirm, reopen, and cancel APIs
    (Doc 09 §27) in Phase 4. Their use cases exist from Phase 3. `POST /work-orders/{id}/start` and
    `PATCH /admin/complaints/{id}` are new.
30. **Demo data has its own organization,** "FieldOps AI Demo", made by `seed-demo`. The command refuses production,
    never contacts Clerk, sends no email, and touches no other organization. The demo people use `example.com` addresses
    and have no login. The command activates them itself, which no other code may do.

### After a release (C, D)

31. **Once work has started, a customer always has to ask.** This also holds after a release put the complaint back into
    `investigation_in_progress`, `pending_assignment_approval`, or `assigned`. "Work has started" means that a
    technician has started work on the open work order at least once, not that the status says so.
32. **Only a `fixed` report cancels a pending cancellation request.** With `not_fixed` the request stays open. An admin
    can decide it in every status from which an admin may cancel, so not while the report is under review.
33. **A released technician keeps access to an earlier job they finished,** but only to that job. They do not see the
    later work order or its updates.

### Settled while Part C was built

- **`ReleaseAssignment` uses the permission `assignment:reject`.** It is the same right: deciding that this person does
  not do the job.
- **The stand-in workflow has exactly two permissions,** `work_order:create` and `lifecycle:advance`.
- **Reasons and comments about staff never reach the customer.** The reason of a release is in the audit log only, and
  the comments of a rejected assignment and of a returned report are not in the status history.
- **Only the first report may be incomplete.** After the technician was asked for the rest, an incomplete one is refused
  instead of saved, because the status does not change a second time.

### Settled while Part D was built

- **An old version never cancels, but it can ask.** If a technician started while the customer was writing, the customer
  gets a request to an admin instead of an error.
- **One open request to cancel at a time.** While a report is under review, an admin cannot decide on it: a "fixed"
  report has already closed it, and a "not fixed" report must first be returned or the technician released.
- **The run number is `reopen_count + 1`.** It needs no counter of its own, and an event that comes late starts no run.
- **The automatic close needs no idempotency key.** The question is open only once.
- **Two commands stand in until later phases:** `close-unconfirmed` for the scheduled task of Doc 08 §14.3, and
  `demo-lifecycle`, which plays whole complaints in the demo organization only.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Set the priority from the severity | Less work for the admin | A customer's choice would order the admin's work | The admin decides |
| Release only before work starts | Fewer status changes | A technician who falls ill blocks the job | The owner needs both |
| Return only eligible technicians | Smaller answer | Nobody can see why the list is empty | The admin must see the reasons |
| Delete time off | Simpler table | The history of who was away is lost | Documents say no hard deletes |
| Keep `asset_type_id` optional | No change to old rows | Every reader must handle a missing type | The migration fills it |
| Wait for the real workflow to test the lifecycle | No stand-in code | No end-to-end test until Phase 7 | Phase 3 must prove the lifecycle without AI |

## Consequences

- **Positive:** the complete lifecycle runs and is tested without AI. Phase 7 replaces the stand-in and changes no rule.
- **Negative / risks:** the stand-in and the dispatcher commands are temporary code. The email address of a technician
  or contact cannot be corrected yet; a wrong one needs a new record.
- **Follow-up work:** Phase 7 needs a route in the graph that returns to `recommend_technician` when a technician is
  released while the run waits for the work (Doc 06 §5.2). The storage provider must be chosen before Phase 4, which has
  an upload screen.

## Documents updated

- Doc 02 §2.5, §2.29, §2.30 — transitions, setup use cases, eligibility details.
- Doc 03 §4.6, §4.7, §4.12, §4.17, §4.18, §15 — transition policy, completion outcome, setup columns, closed questions.
- Doc 06 §5.2 — route after a release.
- Doc 09 §11.1, §11.2, §12.5, §26.3 — review types, eligible technicians, outcome, time off.
- Doc 12 Phases 3 and 7 — parts, completion submissions.
- Doc 08 §6.3, §14.3 — stand-in steps, automatic close.
- `00_changelog.md` — revisions 2.4 to 2.7. `README.md` — demo data, commands.
- Doc 04 §6 changes together with the code that adds each permission.
