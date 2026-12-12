# ADR 0004 — Phase 1 schema decisions

- **Status:** Accepted (2026-12-12)
- **Date:** 2026-12-12
- **Deciders:** Project owner
- **Related docs:** Doc 03 §4.0, §4.4, §4.7, §4.9, §4.10, §6, §8, §15; Doc 04 §5, §8; Doc 06 §7; Doc 12 Phases 1, 3, 4.5, 7; ADR 0002

## Context

Phase 1 creates the first tables. Some points were open, undefined, or different between documents, and the migrations
had to settle them.

## Decision

1. **Approvals share one table, and decisions get their own.** `approval_requests` holds every approval type, with real
   foreign keys to its subjects instead of a generic type and ID pair. `approval_decisions` holds at most one row per
   request, enforced by a unique constraint, and is never edited. Assignments no longer repeat the approver, decision
   time, and rejection reason.
2. **Evidence belongs to a complaint.** `complaint_id` is required and `work_order_id` is optional, because customers
   attach evidence before any work order exists.
3. **The database refuses links between organizations.** Foreign keys between tenant tables include `organization_id`.
   `organizations` and `users` are the only tables without an `organization_id`: one person can belong to several
   organizations.
4. **Workflow tables arrive when first used.** Phase 1 creates `workflow_runs` with `graph_version` and run numbers, and
   the outbox claim columns. `event_receipts` comes in Phase 4.5, `workflow_leases` and the `langgraph` schema in Phase 7.
5. **Missing values are defined:** workflow execution status `pending`; conversation status `active` and `closed`;
   evidence status `pending`, `available`, `rejected`; membership status `invited`, `active`, `inactive`; organization
   status `active`, `inactive`; `organizations.time_zone` (default `UTC`).
6. **User status** is `invited`, `active`, `disabled` (Doc 03). Doc 04's `suspended` is removed.
7. **Idempotency keys** are unique per organization, actor, operation, and key.
8. **Statuses are text with a check constraint,** not PostgreSQL enum types, so a value can be added or removed in an
   ordinary migration.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Decision columns on the request row | One table fewer | A decision can be overwritten; no ID for `decision_id` (Docs 06, 09) | Spike A used a separate record with a unique constraint |
| One approval table per type | Strict foreign keys | Four similar tables and an admin queue that unions them | Explicit subject columns give the same integrity |
| Evidence only on work orders | Simpler | Customer photos on a complaint have no home | Contradicts Doc 03 §4.16 and §4.18 |
| Tenant checks only in code | Simpler foreign keys | One missed check links two organizations | The database check costs little |
| Create leases and receipts now | Schema complete earlier | Tables that nothing reads or writes | Adding a table later is easy |

## Consequences

- **Positive:** duplicate decisions and cross-organization links fail in the database, not only in code.
- **Negative / risks:** each tenant table needs an extra unique constraint on (organization, ID). Foreign keys do not
  check that a work order belongs to the same complaint as its evidence or approval request; use cases must check it.
- **Follow-up work:** Phase 3 adds `asset_type_id` and `service_region_id` to assets with their tables; Phase 7 adds the
  completion report as an approval subject. Priority, severity, and category values are still undefined and get columns
  when they are.

## Documents updated

- Doc 01 §1.11 — repository tree matches Doc 02 §2.9.
- Doc 03 §4.0, §4.4, §4.7, §4.9, §4.10, §4.17, §6, §8, §14, §15.
- Doc 04 §2, §5, §8 — user status; actor context.
- Doc 06 §7 — `pending`.
- Doc 11 §10.3, §27; Doc 12 Phases 1, 3, 4.5, 7, and §10 — what is built when; idempotency scope.
- `00_changelog.md` — revision 2.2.
