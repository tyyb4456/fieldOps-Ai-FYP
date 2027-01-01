# Try the app on Railway

This guide puts the whole app on [Railway](https://railway.com), to try everything in it. For real customers use [a server](install-a-server.md): there, each program is in a container of its own, and the one that opens uploaded files has no keys and no way out.

**Use made-up data only.** The free models of xKiro pass every text on to others. That includes chats, complaints, and parts of the manuals that you publish. So do not upload real manuals here.

## What you need

| What | Notes |
|---|---|
| Railway, the plan Hobby or higher | The smaller plans have too little memory. Everything together needs about 4 to 5 GB, and Railway charges for what is used. Set a limit under **Workspace → Usage** |
| Clerk | The keys of your development instance work (`pk_test_`, `sk_test_`). Its settings are in the README, "Sign-in with Clerk" |
| xKiro | Your key. The free account ends at about 500,000 tokens a day |
| Resend, with a verified domain | README, "Emails about notifications" |

## 1. Make the secrets

In Git Bash, on your computer:

```bash
for name in POSTGRES OWNER APP BACKUP REDIS; do echo "${name}_PASSWORD=$(openssl rand -hex 20)"; done
echo "BACKUP_KEY=fieldops-backup-key-1:$(openssl rand -base64 32)"
```

Keep the result in a password manager, never in the repository. The four passwords of PostgreSQL count from its first start: changing a variable later does not change them in the database.

## 2. Make the five services

Make an empty project. Then five times **Create → GitHub Repo**, always with this repository and the branch `main`. Leave the root directory empty. **The names must be exactly these**, because the services find each other by them.

| Name | `RAILWAY_DOCKERFILE_PATH` | Volume at |
|---|---|---|
| `postgres` | `infra/railway/postgres.Dockerfile` | `/var/lib/postgresql/data` |
| `redis` | `infra/railway/redis.Dockerfile` | `/data` |
| `clamav` | `infra/railway/clamav.Dockerfile` | none |
| `app` | `infra/railway/app.Dockerfile` | `/data` |
| `web` | `infra/railway/web.Dockerfile` | none |

The first deployments fail, because the variables are not there yet. That is all right.

Only `web` gets an address: **Settings → Networking → Generate Domain**, with the port 8080. The others must never have a public address or a TCP proxy.

For `app`, also set:

| Setting | Value |
|---|---|
| Custom Start Command | `python -m app.commands.railway start` |
| Healthcheck Path | `/health/ready` |

For `web`, the Healthcheck Path is `/healthz`.

## 3. The variables

For each service: **Variables → Raw Editor**. What is in `<...>` is yours. What is in `${{...}}` stays as it is: Railway fills it in.

**`postgres`**

```
RAILWAY_DOCKERFILE_PATH=infra/railway/postgres.Dockerfile
POSTGRES_PASSWORD=<step 1>
OWNER_PASSWORD=<step 1>
APP_PASSWORD=<step 1>
BACKUP_PASSWORD=<step 1>
```

**`redis`**

```
RAILWAY_DOCKERFILE_PATH=infra/railway/redis.Dockerfile
REDIS_PASSWORD=<step 1>
```

**`clamav`**

```
RAILWAY_DOCKERFILE_PATH=infra/railway/clamav.Dockerfile
```

**`web`**

```
RAILWAY_DOCKERFILE_PATH=infra/railway/web.Dockerfile
PORT=8080
APP_ENV=staging
DOMAIN=${{RAILWAY_PUBLIC_DOMAIN}}
CLERK_ISSUER=<Clerk: Frontend API URL, with https://>
CLERK_PUBLISHABLE_KEY=<pk_test_...>
```

**`app`**

```
RAILWAY_DOCKERFILE_PATH=infra/railway/app.Dockerfile
RAILWAY_RUN_UID=0
RAILWAY_DEPLOYMENT_DRAINING_SECONDS=140
PORT=8000
APP_ENV=staging
DOMAIN=${{web.RAILWAY_PUBLIC_DOMAIN}}
CLERK_ISSUER=${{web.CLERK_ISSUER}}
CLERK_SECRET_KEY=<sk_test_...>
OWNER_PASSWORD=${{postgres.OWNER_PASSWORD}}
APP_PASSWORD=${{postgres.APP_PASSWORD}}
BACKUP_PASSWORD=${{postgres.BACKUP_PASSWORD}}
REDIS_PASSWORD=${{redis.REDIS_PASSWORD}}
BACKUP_KEY=<step 1>
CHAT_RESPONDER=agent
INVESTIGATION_MODEL=agent
LLM_PROVIDER=xkiro
XKIRO_API_KEY=<your key>
EMAIL_SENDER=resend
RESEND_API_KEY=<re_...>
EMAIL_FROM=FieldOps AI <hello@your-domain>
EMAIL_ONLY_TO=[]
```

- `RAILWAY_RUN_UID=0`: a volume of Railway belongs to root. The start prepares it, and runs each program as an ordinary user.
- `EMAIL_ONLY_TO=[]` sends to everybody who should hear something. With `["you@example.com"]` nobody else gets an email. Invitations come from Clerk and do not look at it.
- Later, for a paid model: `LLM_PROVIDER=openai`, `OPENAI_API_KEY` and `LLM_MODEL`. With `APP_ENV=production` the app refuses xKiro and test keys of Clerk.
- Everything else, such as the addresses of the database and the search in manuals, the start sets itself (`backend/app/commands/railway.py`).

## 4. Deploy

In this order, each after the one before is up: `postgres`, `redis`, `clamav`, `app`, `web`.

The first start of `app` takes some minutes: it makes the tables and gets the two models of the search (60 MB). When something is missing, its log says what, and nothing is started.

Then open the address of `web`. The page for signing in must come.

## 5. The first organization

**This sends a real invitation by email.** Open a shell in `app`: right-click the service, **Copy SSH Command**, and paste it into a terminal with the [Railway CLI](https://docs.railway.com/cli). There:

```bash
cd /app
python -m app.commands.railway run create-organization --name "Try it" --admin-name "Your Name" --admin-email you@example.com --time-zone Asia/Karachi
```

Open the link in the email and sign up. The rest is in [Set up your organization](set-up-your-organization.md).

## 6. Look whether everything works

In the same shell:

```bash
python -m app.commands.railway run state
```

In the first minutes it can say `critical`. After that it should say `ok`, or a warning that you understand: [When something is wrong](when-something-is-wrong.md).

Then try each of these once: a complaint by form and one by chat, the review and the assignment, a job with photos and its report, a made-up manual (its upload shows that the virus scanner works), and an email about a notification.

## Good to know

- **A new version:** each push to `main` deploys by itself. `app` is away for a minute or two. When the database changes, a backup is made first. To decide yourself when it happens, switch off the automatic deployments of all five services.
- **There is no way back with one command,** as there is on a server. An older version may not work with a newer database.
- **The backups are on the same volume as the files,** and this guide has no tried way to restore them at Railway. Use Railway's own backups of the volumes too, and keep nothing here that must not be lost.
- **To stop the costs,** remove the deployments of all services. The volumes stay, and cost a little.

## The demo, for an account with little memory

The whole backend is seven programs, and the trial of Railway is too small for them. With `RAILWAY_MODE=demo` in the variables of `app` there are three: the API, one worker for everything, and the dispatcher.

| | Whole app | Demo |
|---|---|---|
| Complaints, jobs, chat, photos, reports, regular jobs | yes | yes, but fewer things at the same time |
| Manuals: preparing and searching them | yes | **no** |
| Backups | yes | **no** |

- The one worker has the keys of all workers, and also opens uploaded files. So the demo is for made-up data only.
- `run state` warns about the backups.
- The virus scanner can need `CLAMAV_NO_FRESHCLAMD=true` in the variables of `clamav`. Then it gets no new signatures.

**Back to the whole app,** with the plan Hobby or higher: remove `RAILWAY_MODE` from `app` and `CLAMAV_NO_FRESHCLAMD` from `clamav`, make the volume of `app` larger than 500 MB, and deploy both. The data stays. A manual that was uploaded in the demo has to be tried again on its page.

## Try the images on your own computer

It needs about 5 GB of memory for Docker. Write the variables of `app` and the passwords into a file **outside of the repository**, with a made-up `DOMAIN` such as `try.example.test`. Then, in Git Bash:

```bash
export RAILWAY_TRY_ENV=C:/somewhere/try.env DOMAIN=try.example.test CLERK_ISSUER=https://... CLERK_PUBLISHABLE_KEY=pk_test_...
docker compose -f infra/railway/compose.yml up --build -d
curl -H "Host: try.example.test" http://127.0.0.1:18081/health/live
docker compose -f infra/railway/compose.yml down -v    # deletes this trial and its data
```
