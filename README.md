# FieldOps AI

Chat-first field-service coordination. Customers report problems through a conversation, admins review and assign work, and technicians carry it out with AI help. The backend owns business rules, authorization, and the durable lifecycle workflow.

Architecture and the build plan live in [`.docs/`](.docs/). Start with [01 System architecture](.docs/01_system_architecture_and_component_boundaries.md) and [12 Implementation plan](.docs/12_implementation_plan.md). Decisions are recorded in [`.docs/adr/`](.docs/adr/).

## Stack

| Area | Choice |
|---|---|
| Backend | Python 3.13, FastAPI, Pydantic, SQLAlchemy, Alembic, uv |
| Data | PostgreSQL 17 + pgvector, Redis 7 |
| Background work | Celery with Redis |
| AI (later phases) | LangGraph, LangChain |
| Frontend | React + Vite, TypeScript (strict), Tailwind CSS v4, shadcn/ui, TanStack Query, React Hook Form + Zod |
| Auth | Clerk (identity), backend-owned roles and permissions |
| Quality | Ruff, mypy (strict), pytest; oxlint, Prettier, Vitest; GitHub Actions |

## Repository layout

```text
.docs/            architecture documents (00–12) and ADRs
backend/          FastAPI app (app/), tests (tests/), Alembic migrations (migrations/)
frontend/         React + Vite web app for all roles
guides/           guides for the people who use the app
infra/            PostgreSQL init scripts for your computer, and infra/server: the package for a server
spikes/           Phase 0.5 throwaway prototypes (never imported by backend/)
docker-compose.yml  local PostgreSQL + Redis
```

## Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Compose v2)
- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 for you if needed)
- Node.js 24 and npm
- Git

## Getting started

```bash
# 1. Local services (PostgreSQL with pgvector, Redis)
docker compose up -d

# 2. Backend
cd backend
cp .env.example .env          # edit if your ports differ
uv sync                       # creates .venv and installs everything
# fill in the Clerk values in .env (see "Sign-in with Clerk" below)
uv run alembic upgrade head   # creates the tables
uv run python -m app.commands setup-checkpointer   # the tables of the workflow's checkpoints
uv run fastapi dev app/main.py   # http://localhost:8000  (docs at /docs)

# 3. Frontend (new terminal)
cd frontend
cp .env.example .env.local    # fill in VITE_CLERK_PUBLISHABLE_KEY
npm install
npm run dev                   # http://localhost:5173  (proxies /api and /health to :8000)
```

**Redis on Windows:** use `localhost`, not `127.0.0.1`, in `REDIS_URL`. An older Redis installed as a Windows service can own `127.0.0.1:6379` while Docker's Redis answers on `localhost`. Docker's Redis reports version 7.4.

`http://localhost:8000/health/live` should answer `{"status":"ok","env":"development"}`. `/health/ready` also checks PostgreSQL and Redis, and `/health/background` says how the background work is (below). http://localhost:5173 shows the sign-in page.

## Sign-in with Clerk

Clerk confirms who someone is. Our database decides what they may do (Doc 04, ADR 0005). Tests and CI need no Clerk keys.

**Clerk dashboard settings** (once per Clerk application):

- Sign-up is invitation-only (restricted). This closes public sign-up.
- Email address with verification code is on.
- Organizations are off. Do not add custom session claims or token templates.

**Create an organization and its first admin.** This sends a real invitation email to the address:

```bash
cd backend
uv run python -m app.commands create-organization --name "Acme Service" --admin-name "Sara Khan" --admin-email sara@example.com --time-zone Asia/Karachi
```

If the email could not be sent, the command prints how to try again. The person opens the link in the email, signs up, and sees their profile. Nobody can get in without an invitation.

## Demo data

```bash
cd backend
uv run python -m app.commands seed-demo
```

This creates an organization called "FieldOps AI Demo" with an admin, five technicians with different skills, regions, work hours, and time off, two customers, and four assets. You can run it again at any time: it adds what is missing and puts changed demo values back. It never touches other organizations, contacts Clerk, or sends email, and it refuses to run in production. Nobody can sign in as the demo people.

**Watch complaints from start to end:**

```bash
uv run python -m app.commands demo-lifecycle --pause
```

This repairs the demo data first, and then plays three complaints as the demo people: one that is fixed, one that is not fixed and needs a second visit, and one that is cancelled while the work goes on. It prints the status after every step. With `--pause` it waits for Enter before each step, and `--story fixed` (or `not-fixed`, `cancelled`) plays only one. Every run adds new complaints to the demo organization. It also refuses to run in production.

## Try the app without Clerk

This starts the real app and backend with demo people to choose from. It needs no Clerk keys and contacts nobody.

```bash
# Terminal 1
cd backend
uv run python -m devtools.try_it   # http://127.0.0.1:8010

# Terminal 2
cd frontend
npm run dev:local                  # http://localhost:5183
```

Open http://localhost:5183 and choose a person. Their roles are shown. "Maya Lind" has several roles and organizations, and "Noah Berg" has none. The lifecycle workflow and the code of the workers run too, without Celery, so a complaint moves on by itself after an approval.

You can also invite people there: add a technician or a contact person under Setup and press "Invite". No email is sent. After a moment, the person is in the list of people who can sign in. Invitations to addresses that end with `@refused.example.com` fail, to see how that looks.

To try what the assistant can do, without a model, write the name of a tool in the chat, for example `/cancel_complaint We bought a new one.` as a customer or `/get_my_schedule` as a technician. All of them are in `backend/devtools/rehearsal.py`. The cards and their buttons are the real ones.

To talk with the real assistant, put a key in `XKIRO_API_KEY` in `backend/.env` and start the backend with `uv run python -m devtools.try_it --agent`. Then choose a person: customers, admins and technicians have the chat. Write only made-up text, because it goes to xKiro.

It uses its own local database, `fieldops_demo`, and never the one in `DATABASE_URL`. It creates and migrates that database if necessary. Only this computer can reach it. The code is in `backend/devtools/` and `frontend/local-sign-in/`, and is not part of the app or its build.

## The API contract

`frontend/api-types/openapi.json` describes the API, and `frontend/src/lib/api/schema.ts` has the TypeScript types made from it. Never edit either by hand. After a change to the API:

```bash
cd backend && uv run python -m devtools.openapi
cd ../frontend && npm ci --prefix api-types && npm run api-types && npm run typecheck
```

CI fails when one of them is out of date. The generator needs TypeScript 5, so `api-types/` is a small package of its own.

## Background work

Three programs do what nobody waits for. Start each in its own terminal, in `backend/`. They need Postgres and Redis (`docker compose up -d`) and a migrated database.

```bash
uv run python -m app.commands dispatch-outbox --watch   # 1. the dispatcher
uv run celery -A app.workers.celery_app worker          # 2. the worker
uv run celery -A app.workers.celery_app beat            # 3. the clock
```

The workflow has its own queue, `workflow`, from Phase 7. A worker without `-Q` does not listen to it. Start a fourth one for it:

```bash
uv run celery -A app.workers.celery_app worker -Q workflow   # add --pool=threads on Windows
```

The files of the knowledge base, and the PDFs of complaints and jobs, have the queue `ingestion`. Its worker does one job at a time:

```bash
uv run celery -A app.workers.celery_app worker -Q ingestion --concurrency 1   # add --pool=threads on Windows
```

**On Windows,** start the worker with threads, because Celery's default does not work there:

```powershell
uv run celery -A app.workers.celery_app worker --pool=threads
```

Stop each with Ctrl+C. Nothing is lost while one is not running: the work waits in the database. When Redis has lost its messages, a regular job sends them again. `devtools.try_it` needs none of them.

| Program | What it does | Without it |
|---|---|---|
| Dispatcher | Gives saved events to the code that reacts to them | Complaints stop at `approved`, and no invitation is sent |
| Worker on `workflow` | Takes the steps of the lifecycle | Complaints stop at `approved` |
| Worker on `ingestion` | Checks new documents of the knowledge base, and prepares their text. Scans the PDFs of complaints and jobs | Documents cannot be published, and these PDFs cannot be opened |
| Worker | Sends and cancels invitations through Clerk, sends emails about notifications, checks and applies CSV imports, and does the regular jobs | Invitations stay "not sent yet", and emails and imports wait |
| Beat | Starts the regular jobs: every hour it closes unconfirmed complaints, marks expired invitations and imports, deletes old import files, deletes unused photos and files, deletes the saved stream of old chat answers, deletes the files of refused documents, and reminds customers once of an open question, and counts or deletes old data, and every 10 minutes it looks for forgotten invitations, emails, imports, jobs of documents, and files that wait for their virus scan | These jobs do not run |

Several dispatchers and workers can run at the same time, but only one beat. The worker sends **real emails** if `.env` has a Clerk key. Clerk sends at most 100 invitations per hour for the whole application. The others wait and go out later.

The programs wait when the database or Redis is away, and go on by themselves.

### Is everything alive?

```bash
uv run python -m app.commands state          # for people
uv run python -m app.commands state --json   # for programs
```

It shows who is at work, what waits, and what is a problem. It ends with 0 (`ok`), 3 (`warning`) or 4 (`critical`). On your own computer it is `critical` while you do not run all of the programs above. [guides/when-something-is-wrong.md](guides/when-something-is-wrong.md) says what each alert means, what to do first, and how to follow one complaint through the logs.

The logs hold no names, texts or file names, only IDs. The text of an error is only shown in development.

### Backups

On your own computer you need none. To try it:

```bash
uv run python -m app.commands backup new-key --to ../backup.key   # once. Git ignores *.key
uv run python -m app.commands backup            # one now; also: list, check, --watch, --before-release
uv run python -m app.commands restore newest    # into an empty database and an empty folder
uv run python -m app.commands restore finish    # after the workers have started
uv run python -m app.commands check-files       # rows without their files, and files without a row
```

Set `BACKUP_FOLDER`, `BACKUP_KEY_FILE` and `PG_TOOLS_CONTAINER=fieldops-postgres-1` in `backend/.env` first. `pg_dump` then runs in a second container of the same image, so it always has the right version. The commands are also written for Windows, in PowerShell and Git Bash, but nobody has tried them there yet. A restore never writes over anything: it refuses a database that has tables.

A backup has the database, with the checkpoints of the workflow, and the uploaded files. It is encrypted, and useless without the key file. What to do on a server, and when something is lost, is in [guides/restore-a-backup.md](guides/restore-a-backup.md).

### Old data, and deleting on request

```bash
uv run python -m app.commands retention list    # all data, and how long it stays
uv run python -m app.commands retention show    # what is due; also: on, off, approve
uv run python -m app.commands erase find NAME   # then: erase person ID, or erase customer ID
```

At first the app only counts what is old. Everything that was typed about a complaint, and its files, go 24 months after its end (`CONTENT_RETENTION_MONTHS`), and the complaint stays with its number, dates and status. How to switch it on, and what to do when somebody asks for their data to be deleted, is in [guides/delete-data.md](guides/delete-data.md).

A new table or a new column with text needs a place in `app/domain/retention/data.py`. A test says so.

### Emails about notifications

Everything that people should know is in the app. The most important news also comes by email, if somebody switches it on. `EMAIL_SENDER` in `backend/.env` is `off` by default. To try it with one real email to yourself:

1. Make an account at [Resend](https://resend.com), add a domain there and verify it. Make a key that can only send.
2. Set `RESEND_API_KEY`, `EMAIL_FROM` (an address of this domain), `EMAIL_ONLY_TO=["you@your-domain"]` and `EMAIL_SENDER=resend`.
3. Start the API, the web app, the dispatcher and the worker again. The person who should get the email must have your address in the app.
4. Do something that sends an email (Doc 08 §14). For example, report a problem as a customer, and refuse it as an admin. These must be two people, because nobody gets an email about their own action.

With `EMAIL_ONLY_TO`, nobody else gets an email. In development an empty list means nobody at all, and addresses of example.com never get one. `devtools.try_it` sends none. Admins see emails that failed under “Setup”, “Failed emails”.

### The dispatcher

Every business change saves an event with it. This command gives the events to the workers. The events of the lifecycle go to the `workflow` queue, where the lifecycle workflow reacts to them: after an approval it creates the work order and asks an admin to choose a technician, it asks a technician for missing details of a report, and after an accepted report it finishes the work order and asks the customer whether the problem is fixed. Without a worker on the `workflow` queue, complaints stop after the admin's decision. The events of invitations and imports go to the other queues. Without `--watch` it runs once. Events that nothing reacts to yet stay saved.

### Uploaded files

Uploaded files are in the folder `backend/storage/`, which Git ignores. The API and every worker need the same folder. Set `STORAGE_FOLDER` to move it. Outside local development it must be an absolute path outside the code. `devtools.try_it` uses `backend/storage-local/` instead.

Customers and technicians can add photos and PDF files: up to 10 MB each and 20 per complaint. Each person can send 60 files an hour (`FILES_PER_HOUR`). A photo is saved upright and without its location. A file that was chosen for a form but never sent with it is deleted after a day (`UNUSED_FILE_HOURS`). Files are only downloaded through the API, by people who may see them. A PDF can be opened only after a virus scan (`MALWARE_SCANNER`, see “The knowledge base”): with `off` it stays “being checked”. The scan is done by the worker on `ingestion`. Photos need none, because the server writes them anew.

How admins import their data is in [Set up your organization](guides/set-up-your-organization.md).

### The knowledge base

Admins add manuals and parts lists as PDF files under “Knowledge”: up to 50 MB and 500 pages, and 20 files an hour (`DOCUMENTS_PER_HOUR`). Each file stays in quarantine until a virus scan and a look into the PDF have passed. Then its text is read, cut and embedded in the background, which can take half an hour for a long manual. The admin compares the text with the original and publishes it. From then on, technicians find it under “Knowledge” and can open it at the right page. The search is in English. Without `EMBEDDER`, it only finds exact codes.

`MALWARE_SCANNER` in `backend/.env` says who looks for viruses. With `off` (the default) **no document passes**, and no PDF of a complaint or job can be opened. On Windows use `defender`, the scanner of Windows with English messages. `fake` is only for made-up files, and staging and production refuse it. `devtools.try_it` uses the fake one.

On a server use `clamav`. It runs in a container of its own and needs about 1 GB of memory:

```bash
docker compose --profile clamav up -d --wait
```

- **It gets new signatures by itself** from `database.clamav.net`, so the server must reach this host. With signatures older than 7 days (`CLAMAV_MAX_SIGNATURE_DAYS`) no PDF passes. The log warns after 3 days.
- **Keep its settings** from `docker-compose.yml`. With the standard ones, ClamAV says “OK” about files that it has not looked into. The app tries this with two harmless files, and uses no scanner with wrong settings.
- **Never open its port to others.** It has no password. `CLAMAV_HOST` and `CLAMAV_PORT` say where it is.
- **Encrypted PDFs do not pass,** also those that open without a password and only forbid changes. A document is refused with “password”. A PDF of a complaint or job stays closed.

**PDFs are opened only by processes without a network.** That works on Linux with Intel, AMD or ARM processors. On Windows there is no such block, so use Windows only for development. On other systems no PDF is opened. Do not run the worker as root: then the block has a way around it.

`EMBEDDER` says who prepares the text for the search. With `off` (the default) **no document can be published**. Use `local`, two small models on this computer: no text leaves it. One finds the nearest pieces, and the other reads them with the question and puts them in order, which takes about 2 seconds more for a question without a known code. Get both once, 60 MB, into `backend/knowledge-local/models` (or `EMBEDDING_MODELS_FOLDER`):

```bash
uv run python -m app.commands fetch-embedding-model
```

`fake` is for tests and for trying the app, and staging and production refuse it. After a change from one to another, `uv run python -m app.commands prepare-knowledge` prepares all published documents again.

### The chat

The chat is off until `CHAT_RESPONDER` says who answers. With `CHAT_RESPONDER=stand_in` in `backend/.env`, a simple stand-in answers: it says that it is one, and it only looks up what fits the conversation. Production refuses the stand-in. `devtools.try_it` switches it on by itself. In the app, customers find the chat under “Conversations”, and admins and technicians under “Assistant”. It can also be opened from a complaint or a job.

With `CHAT_RESPONDER=agent` a real model answers customers, technicians and admins. For customers it can look up complaints, equipment, and open questions. Technicians and customers can ask about the published documents, each about those for them, and below the answer stands which document and page it is from. **The parts of a document that fit a question then go to the provider of the model.** For customers it can also prepare a report of a new problem, a cancellation, and more, which the customer confirms with a button. Put a key in `XKIRO_API_KEY`, and free models of [xKiro](https://xkiro.com) answer. **Use them only with made-up data:** your texts go to xKiro and from there to other companies. Staging and production refuse this provider. With `LLM_PROVIDER=openai`, `LLM_MODEL` and `OPENAI_API_KEY` another model answers, and every answer costs money. Without a key the chat stays hidden. All settings are in `backend/.env.example`.

Before an admin chooses a technician, the workflow looks at the job. With `INVESTIGATION_MODEL=off` (the default) it writes down only what the database knows: the equipment and the skills that the job needs. With `INVESTIGATION_MODEL=agent` the model above investigates it and may search the published documents. Its findings show their sources. When the model fails, has no key, or today's tokens are used up, the report says so and the job goes on. The technicians who may do the job are ranked by fixed rules, never by a model. After 3 rejections the admin chooses a technician by hand.

To see how well a model answers, run `uv run python -m devtools.evaluate` in `backend`. It shows what it would ask and what it may still use, and asks nobody. With `--run` it asks the model the made-up cases that are still missing for the rules of now, prints every answer, and marks the ones to look at. `--group attacks` or `--case gas` chooses only some. `--report` compares all results with the targets. Every call and every answer is kept in `backend/devtools/evaluation_runs.json`. The limits are in `backend/devtools/evaluation_budget.py`, and no call is sent that could pass them. It uses databases of its own, which it deletes at the end. `--admin` does the same for the assistant of the admins, and `--technician` for the one of the technicians, each with its own list, limits and targets.

`uv run python -m devtools.evaluate_documents` does the same for answers from documents, for all three assistants that can search. `--text` shows every made-up document and question that it can send.

To measure the search in manuals, run `uv run python -m devtools.knowledge.load all`, then `uv run python -m devtools.knowledge.measure embed` and `... measure search` in `backend`. It needs PostgreSQL, the manuals of `backend/devtools/knowledge/manuals.json` and two embedding models in `backend/knowledge-local/`, which Git ignores. It calls nobody and stores nothing in the database. Embedding everything with both models and both sizes takes about half an hour, and goes on where it was stopped. Then `uv run python -m devtools.knowledge.built` asks the search of the app itself, which takes about 20 minutes.

Each person can send 60 messages an hour (`MESSAGES_PER_HOUR`). There are limits for requests, searches, complaints, notes and cancellations too (`backend/.env.example`). They are counted in Redis, and without Redis they do not count. Answers are written by the API itself, so the worker is not needed for them. If you restart the API during an answer, the answer stops, and you can try again.

**To switch something off,** for example after a problem, name it in `AGENTS_OFF` or `TOOLS_OFF` in `backend/.env`, and restart the API and the workers: `AGENTS_OFF=admin`, or `TOOLS_OFF=create_complaint,admin.get_complaint_details`. With a wrong name they do not start.

### Close complaints by hand

```bash
uv run python -m app.commands close-unconfirmed
```

This closes complaints whose customer did not say within 7 days whether the problem is fixed. Each organization can have its own number of days. The worker does the same every hour, and you can also run it yourself as often as you like. It works in all organizations.

## A server

`infra/server` has everything for one server: two images, twelve containers, and one script. [Install a server](guides/install-a-server.md) says how, word for word, and [A new version, and the way back](guides/release.md) what comes afterwards. Do not use `docker-compose.yml` there: it is for your own computer.

| What | Where |
|---|---|
| The script for everything | `infra/server/fieldops` |
| The containers, their networks, and who gets which secret | `infra/server/compose.yml` |
| The images | `infra/server/app.Dockerfile`, `infra/server/web.Dockerfile` |
| The proxy | `infra/server/web/` |
| The users of the database | `infra/server/postgres/users.sql`, `backend/app/infrastructure/database/rights.py` |
| How each program starts, and what stops it | `backend/app/commands/start.py` |
| Whether the version before works with a new database | `oldest_app` in each migration, `backend/app/commands/facts.py` and `release.py` |

| Guide | For |
|---|---|
| [Install a server](guides/install-a-server.md) | The first day |
| [A new version, and the way back](guides/release.md) | Each release |
| [When something is wrong](guides/when-something-is-wrong.md) | Each alert, and what to do first |
| [When something bad has happened](guides/incident.md) | Somebody has seen what they should not, a key is known, data is lost |
| [Backups, and the way back](guides/restore-a-backup.md) | The database or the server is lost |
| [Replace a secret](guides/replace-a-secret.md) | Once a year, and when somebody leaves |
| [Deleting data](guides/delete-data.md) | Old data, and somebody who asks for it |

**To try the app without a server,** there is [Railway](guides/deploy-on-railway.md), for made-up data only (`infra/railway`, ADR 0018).

No image may be published before the licence is decided (Doc 12).

## Running checks

| | Backend (`backend/`) | Frontend (`frontend/`) |
|---|---|---|
| Lint | `uv run ruff check .` | `npm run lint` |
| Format | `uv run ruff format .` | `npm run format` |
| Types | `uv run mypy` | `npm run typecheck` |
| Unit tests | `uv run pytest` | `npm test` |
| Integration tests | `uv run pytest -m integration` (needs Docker services) | — |
| Workflow proof, with real worker processes | `uv run pytest -m proof` (needs Docker services) | — |
| A whole server that breaks | `uv run pytest -m failures` (needs Docker; about 10 minutes) | — |
| The package for a server | `uv run pytest -m server tests/server/test_package.py` (needs Docker, root and 8 GB of memory; about 10 minutes) | — |
| A new version, and the way back | `uv run pytest -m server tests/server/test_release.py` (the same; about 30 minutes) | — |
| The rehearsal, word for word with the guides | `REHEARSAL=1 uv run pytest -m server tests/server/test_rehearsal.py -s` (only on a computer to throw away; about 25 minutes) | — |
| Tests with the real ClamAV | `uv run pytest -m clamav` (needs `docker compose --profile clamav up -d --wait`) | — |
| Build | — | `npm run build` |
| End-to-end tests | — | `npm run test:e2e` (needs Docker services; once: `npx playwright install chromium`) |

Pre-commit hooks (optional but recommended):

```bash
cd backend && uv run pre-commit install --config ../.pre-commit-config.yaml
```

Integration tests create their own temporary databases and drop them. They never touch your development data. The end-to-end tests start the app and the backend themselves, with an empty database `fieldops_e2e`.

The tests of backups need PostgreSQL in a container of this computer (`docker compose up -d`), because they use `pg_dump` in a second one.

The tests of failures start a PostgreSQL container of their own for each test, kill programs, and tidy up afterwards. `BAD_DAY_SECONDS=600` makes the bad day longer, and `BAD_DAY_SEED=5` repeats one. When you stop them with force, remove what is left: `docker rm -f $(docker ps -q --filter name=fieldops-house-)`.

**How many people the app can serve** is measured by hand, and not in CI, because every computer is different:

```bash
uv run python -m devtools.load --people 200 600 --processes 2   # the first time it makes 6 GB of data
uv run python -m devtools.load --people 200 --chats 24 --processes 3
uv run python -m devtools.load --delete
```

It ends with 1 when more than 5 of 100 pages need longer than half a second. What we have measured is in Doc 11 §14.4.

CI (`.github/workflows/ci.yml`) runs all of the above on every pull request, except the load. `.github/workflows/scans.yml` also looks for known weak points in the packages, and does so every Monday too. To look yourself, run `uv audit` in `backend/` and `npm audit` in `frontend/`.

## Database migrations

Run these in `backend/`. The database URL comes from `DATABASE_URL`.

```bash
uv run alembic upgrade head                                          # apply all migrations
uv run python -m app.commands setup-checkpointer                     # after each upgrade; safe to repeat
uv run alembic revision --autogenerate --rev-id 0008 -m "short name" # draft a new one from the models
uv run alembic check                                                 # do models and migrations agree?
```

**On a server use only `uv run python -m app.commands migrate`.** It wants a backup of the last hour, waits at most 5 seconds for a lock, and does both steps. `alembic` itself refuses to work there.

To see what a migration does to a full database, `uv run python -m devtools.much_data --complaints 200000 --back-to 0037` makes one of its own, measures every later migration, and deletes it. It needs about 8 GB of disk. Use fewer complaints for a quick look.

The rules for a new migration are in Doc 03 §13, and `test_migration_rules.py` checks them. Each one says with `oldest_app` which version of the app still works with it. An index on a table with many rows is made with `create_index` of `migrations/steps.py`, in a migration of its own.

Always review a drafted migration: autogenerate misses changes to check constraints, but the integration tests catch them. A new table extends `TenantBase`, and its links to other tenant tables use `tenant_fk` (ADR 0004). Never edit a migration after it is merged.

## Environment variables

- Backend: [`backend/.env.example`](backend/.env.example). Loaded by `app/config.py` (pydantic-settings). `APP_ENV` is one of `development`, `test`, `staging`, `production`.
- Frontend: [`frontend/.env.example`](frontend/.env.example). Only `VITE_*` variables reach the browser, so they must never hold secrets. A server writes its Clerk key for the browser into `/config.js` instead, so one build fits all servers.
- Real `.env` files are gitignored. On a server, each secret is a file of its own in `/etc/fieldops/secrets`, and the settings are in `/etc/fieldops/settings.env` (`infra/server/settings.example.env`). Each environment has its own database, Redis, Clerk instance, and API keys (Doc 11 §24).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the branch strategy, commit conventions, and the definition of done.
