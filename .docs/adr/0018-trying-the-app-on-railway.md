# ADR 0018 — Trying the app on Railway

- **Status:** Accepted
- **Date:** 2026-12-31
- **Deciders:** Owner
- **Related docs:** Doc 11 §8.4, §24, ADR 0010, ADR 0016

## Context

The owner wants to try the whole app on the internet, with every feature on, without looking after a server. The package in
`infra/server` needs a Linux computer with Docker Compose, its own certificate and files for secrets. Railway gives none of
these: it ends the HTTPS itself, secrets are variables, and a volume belongs to one service. But the API and the workers need
the same files.

## Decision

1. **Railway is a place to try things, with made-up data.** `infra/server` stays the way for real customers, and nothing in it changes.
2. **All programs of the backend run in one container** with one volume. It is built like the image of a server. It has a Dockerfile of its own only because Railway refuses `--mount=type=secret`, and a test compares the two.
   `python -m app.commands.railway start` prepares the volume and the database, and starts each program again when it ends.
3. **Each program still gets only its own secrets,** and its own user of the database. A test compares this with `infra/server/compose.yml`.
4. **PostgreSQL, Redis, ClamAV and the web app are services of their own.** Only the web app has a public address.
5. **`staging` may use the free models of xKiro.** The owner decided it on 2026-12-31. Before, every deployed app refused
   them (ADR 0010). `production` still does.
6. **Before the database changes, a backup is made,** as in a release.

7. **A demo with less memory** (the owner decided it on 2027-01-01). With `RAILWAY_MODE=demo` one worker with threads takes
   all queues and has beat in it. There are no backups, and no search in manuals. Without the variable everything runs, as
   before. The worker of the demo has the keys of all workers, which is another reason for made-up data only.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| A service for each program, and files in an object storage | As separate as on a server | A new storage, a new package, and backups that work differently | Much work for a place to try things. It is the way to go if Railway should ever have real customers |
| A server of our own | Ready and tested, more separate | Somebody has to look after it, and it needs a domain | The owner wants to try the app first |
| PostgreSQL and Redis from the templates of Railway | Less to build | Other versions, and no users with fewer rights | The app refuses a user who can switch off the protection of the audit |

## Consequences

- **Positive:** the whole app runs with one guide, and a server is not touched.
- **Negative / risks:** the worker that opens the files of strangers shares a container and a user with programs that have keys,
  and it can reach the internet. A fault in the reading of PDFs could therefore reach those keys. There is one API and not two,
  a deployment stops the app for a minute or two, and restoring a backup was not tried at Railway. ClamAV has no password, so
  whoever is in the private network can ask it.
- **Follow-up work:** the first real deployment has to show whether the guide is right.

## Documents updated

- Doc 11 §24 — a second place to run.
- ADR 0010 — xKiro in staging.
- `00_changelog.md` — revision 2.63.
