# FieldOps AI: instructions for Claude

Read [`.docs/project_status.md`](.docs/project_status.md) first. It says what is done, what comes next, and which problems are known. Then read what the task needs:

- [README.md](README.md): how to run, test and migrate
- [CONTRIBUTING.md](CONTRIBUTING.md): branches, commit messages, code conventions, definition of done
- [`.docs/12_implementation_plan.md`](.docs/12_implementation_plan.md): the phases
- `.docs/01` to `11` for the design, and `.docs/adr/` for decisions. The newest changes are at the end of `.docs/00_changelog.md`.

## How we work

- Use simple English in explanations and documents.
- **Plan first.** For each phase, and for each part of it, give the plan, your recommendations and your open questions. Then stop and wait for the owner's OK.
- One branch per part, from the newest `main`: `feat/p11a-short-name`. Stop after each part.
- After the owner accepts the plan, you may commit and push that branch. Never push to `main` and never merge: the owner merges.
- Only the packages in the accepted plan. Ask before adding another.
- Decisions go into an ADR, the documents they change, and the changelog. The exit check of a phase goes into Doc 12.
- At the end of each part, update `.docs/project_status.md` in the same branch.

## Never without the owner's OK

- A call to a real model, free or paid. Tests use fake models.
- A real email, also an invitation through Clerk.
- Text of customers or of manufacturers' manuals in Git, in CI, or sent to xKiro. xKiro gets made-up text only.
- Reading or printing the values in `.env` files.

This repository is public. Commit no secrets, personal data or paths of somebody's computer.

## Docker images

Use exactly these tags everywhere. Ask before using another version.

| Need | Image |
|---|---|
| Postgres | `postgres:17-alpine` |
| Postgres with vector search | `pgvector/pgvector:pg17` |
| Redis | `redis:7.4-alpine` |
| Virus scanner | `clamav/clamav:1.5.5` |
| Base of the backend of a server | `python:3.13.18-slim-trixie` |
| Building the web app (not in the result) | `node:24.24.0-bookworm-slim` |
| Proxy of a server, and the web app | `nginx:1.30.9-alpine` |

## Checks before a push

Run what `.github/workflows/ci.yml` runs, for the side you changed. Easy to forget:

- `uv run mypy` without a path, so that it includes the migrations and tests.
- After a change to the API: the contract and its types (README, "The API contract").
- After a change to `allowed_actions` or an endpoint: `tests/integration/test_endpoints.py`.
- A new tenant table needs a row in `tests/integration/world.py`.
- A new table needs a place in `devtools/much_data.py`, and a new migration follows the rules in Doc 03 §13 (`test_migration_rules.py`) and says with `oldest_app` which app still works with it. Otherwise a release stops the app.
- A new table, or a new column with text, needs a place in `app/domain/retention/data.py`: what it says about people, how long it stays, and what happens then. Doc 03 §12 has the same list. A new column with words of people must also be emptied (`app/infrastructure/retention/contents.py`).
- A new list or page needs a place in `tests/integration/test_statements.py`. A list asks the database once, and not again for each row.
- What a person has typed goes into the audit only as `reason`, never as `code` or in `changes`.
- A new secret, or a setting that a server must have, needs a place in `infra/server/compose.yml` for the programs that use it, and in `app/config.py` (`NEEDS_CLERK` and the like).
- The same secret, setting or program also needs a look at `app/commands/railway.py` and `guides/deploy-on-railway.md` (ADR 0018).
- A new queue needs a worker in `PROGRAMS` of `app/commands/start.py`, and a new container a place in `PROGRAMS`, `WORKERS`, `SENDERS` or `APIS` of `infra/server/fieldops`.
- Another number of `ENVELOPE_VERSION`, `WORKFLOW_ENVELOPE_VERSION` or `LIFECYCLE_VERSION`, or another library of the workflow, means that a release has no way back. Say so in the plan.
- A row of the audit is never locked or changed: the user of the app has no right for it (`app/infrastructure/database/rights.py`).
- A new column `storage_key` needs a source in `app/infrastructure/storage/inventory.py`. Otherwise its files are not in the backup.

Integration tests, in `backend/`: `uv run pytest -m integration <files>`. Without `-m integration` they are skipped. Those of backups need PostgreSQL in a container, because `pg_dump` runs in a second one next to it. Those of a whole server that breaks: `uv run pytest -m failures`, which starts containers of its own. Those with the real ClamAV: `docker compose --profile clamav up -d --wait`, then `uv run pytest -m clamav`.

- **In a cloud session:** run the related files while you work, and the full suite before the last push of a part.
- **On the owner's computer:** only the related files, because it is slow. CI runs the full suite.

Tests of the package for a server, with its real images: `uv run pytest -m server tests/server/test_package.py`, as root and alone. They need 8 GB of memory and about 10 minutes. Those of a release (`test_release.py`, about 30 minutes) take the version before from `origin/main` or the newest tag. In a cloud session `RESTART_DOCKER` stays unset, because that test stops every container.

Say which tests ran, which did not, and why. Run the end-to-end tests alone, not next to the integration tests. At most two groups of integration tests at the same time.

## In a cloud session

`CLAUDE_CODE_REMOTE` is `true` there.

1. Run `bash infra/cloud/start.sh` first, and again when the machine was restarted. It starts PostgreSQL and Redis from `docker-compose.yml` and brings the packages up to date. Do not use the PostgreSQL 16 and Redis 7.0 that are installed on the machine.
2. The project needs Node 24, and the default there is 22. Put it first in every command with node or npm: `PATH=/opt/node24/bin:$PATH npm test`.
3. Run long commands in the background and write their full output to a file.
4. Commit and push your branch often. Work that is not pushed is lost when the machine is taken away.
5. There are no real keys, no manuals and no development database. Tests need none of them. If a task does, say so and leave it for the owner's computer.
6. A blocked download means that its host is missing in the environment's network settings. Tell the owner which host. Do not work around it.

At the end of a part with a migration, tell the owner what to run after pulling.

## On the owner's computer (Windows)

- The development database may be migrated without asking, but back it up first. Migrate only in a later step, after checking that the backup file exists. Ask before deleting its data.
- In Git Bash, put `MSYS_NO_PATHCONV=1` before `docker exec` and `docker cp`, or paths like `/tmp/x` are changed.
- Use `localhost` for Redis, not `127.0.0.1`: an old Redis of Windows answers there.
- Start Celery workers with `--pool=threads`.
- Leave the untracked folder `.impeccable/` alone.
