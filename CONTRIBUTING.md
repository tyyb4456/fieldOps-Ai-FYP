# Contributing to FieldOps AI

## Branch strategy

- `main` is always releasable and protected: changes land only through pull requests with green CI.
- Work on short-lived branches cut from `main`:
  - `feat/<phase>-<short-name>` — e.g. `feat/p1-db-foundation`
  - `fix/<short-name>`
  - `chore/<short-name>` — tooling, CI, dependencies
  - `docs/<short-name>`
  - `spike/<name>` — Phase 0.5 prototypes, code under `spikes/` only
- Squash-merge pull requests. Delete the branch after merging.
- A version for a server is a tag `vMAJOR.MINOR.PATCH` on `main` ([guides/release.md](guides/release.md)). A tag never moves.

## Commit messages

[Conventional Commits](https://www.conventionalcommits.org/): `type(scope): summary`

- Types: `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `ci`, `build`.
- Scopes: `backend`, `frontend`, `infra`, `docs`, `spikes`.
- Example: `feat(backend): add complaint status transition policy`.

## Code conventions

**Backend**
- Layout follows Doc 02 §2.9. Routers stay thin; business rules live in `application/` use cases and `domain/`.
- Every protected use case checks authorization and tenant scope (Doc 04). Actor and organization come from the trusted context, never from request bodies or model output.
- Ruff and mypy (strict) must pass. Prefer explicit types over `Any`.
- New tables come with an Alembic migration. Migrations are never edited after they are merged.
- A migration must not stop people who work, nor the version of the app that is still running (Doc 03 §13). It says with `oldest_app` which version still works with it.

**Frontend**
- Layout follows Doc 10 §5. Route modules are thin; logic lives in `src/features/`.
- Use shadcn/ui primitives from `src/components/ui/` and design tokens, not ad-hoc colors.
- Server data goes through TanStack Query, never copied into Zustand.
- UI permission checks are hints only; the backend is the authority.

**Both**
- No secrets in code. Add new variables to the matching `.env.example` with a comment.
- Do not log prompts, transcripts, tokens, or customer data (Doc 11).

## Definition of done

A task is `Done` only when (Doc 12 §11):

1. Acceptance criteria are met.
2. Tests cover it, including negative authorization and tenant-isolation cases where relevant.
3. CI is green.
4. Docs are updated, and an ADR is written for foundational decisions (Doc 12 §12; template in `.docs/adr/0000-template.md`).
5. It is reviewed and merged.

## Issue board and labels

Use a GitHub Project board with the statuses from Doc 12 §11: `Not started`, `Ready`, `In progress`, `Blocked`, `In review`, `Done`.

Labels:

| Group | Labels |
|---|---|
| Type | `type:task`, `type:bug`, `type:spike`, `type:docs`, `type:chore` |
| Phase | `phase:0`, `phase:0.5`, `phase:1` … `phase:13` |
| Area | `area:backend`, `area:frontend`, `area:ai`, `area:infra`, `area:security` |
| Priority | `priority:high`, `priority:medium`, `priority:low` |

Milestones map to Doc 12 §8: Milestone 0 (Risky core proven) through Milestone 7 (Production pilot).

## Architecture changes

Do not silently change architecture in code. Follow Doc 12 §12: write an ADR in `.docs/adr/NNNN-title.md`, update the affected documents, and add an entry to `.docs/00_changelog.md`.
