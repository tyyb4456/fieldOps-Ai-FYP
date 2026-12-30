# Backups, and the way back

This guide is for whoever looks after the server. The first part is for a quiet day. The second part is for the day on which something is lost.

**On a server that was made with [Install a server](install-a-server.md)**, `sudo fieldops` does most of this, and the short way is below. What follows after it says the same in single steps, for every other computer. There, a command begins with `uv run python -m app.commands`, in the folder `backend/`.

## On a server: the short way

| What | How |
|---|---|
| The key, the settings and the program for the backups | `sudo fieldops install` has made them. Copy the key: [step 4](install-a-server.md#4-keep-the-key) |
| Which backups are there | `sudo fieldops backup list` |
| One now | `sudo fieldops backup` |
| Only files are gone | `sudo fieldops run restore files` |
| **The database is lost or broken** | `sudo fieldops restore` |
| **The whole server is lost** | See below |

`sudo fieldops restore` asks before it does something. Read "First stop, and think" below before you answer. It stops the app, keeps the old database as `fieldops_old_...` and the old files as `old-...`, brings back the newest backup, waits until the old work is done, opens the app again, and makes a new backup. When it breaks off, the app stays stopped: read what it says, and use the same command again. For another backup than the newest: `sudo fieldops restore ID`.

**The version of the app must fit.** A backup can only be brought back by the version that made it, or by a newer one. After `fieldops back` that matters: the backups since then have the database of the newer version. When it says that a backup is "too new for this version of the app", nothing was changed. Take the newer version: `sudo git -C /opt/fieldops checkout VERSION`, and once more `sudo fieldops restore`. `sudo fieldops versions` shows which ones were here.

Afterwards read step 7: who has to be told what. The old database and files need as much space as the new ones. When everything is right, for example after a week, delete them:

```bash
sudo fieldops psql -c '\l'                                  # shows the names
sudo fieldops psql -c 'DROP DATABASE fieldops_old_...'
sudo fieldops compose run --rm commands sh -c 'ls /data/files'
sudo fieldops compose run --rm commands rm -r /data/files/old-...
```

**When PostgreSQL itself does not start any more,** because its files are broken, `restore` cannot rename the old database. Then keep a copy of its files, and begin with an empty one:

```bash
sudo fieldops stop
sudo tar -C /var/lib/docker/volumes -czf /srv/fieldops/broken-database.tgz fieldops_postgres
sudo fieldops compose rm -f postgres
sudo docker volume rm fieldops_postgres
sudo fieldops restore
```

**The whole server is lost.** On the new one:

1. Steps 1 and 2 of [Install a server](install-a-server.md), with the copy of your settings. Take the version that was on the lost server, or a newer one.
2. Copy the backups to `/srv/fieldops/backups`, with the folder `erasures`.
3. Put the key back, before anything else makes a new one:

   ```bash
   sudo install -d -m 0700 /etc/fieldops/secrets
   sudo install -m 0400 -o 10001 YOUR-COPY-OF-THE-KEY /etc/fieldops/secrets/backup_key
   ```

4. `sudo fieldops restore`, and not `install`. It asks for the key of Clerk first.
5. When emails were on: `sudo fieldops secret set resend_api_key`, and `sudo fieldops start`.
6. Let the name of the app lead to the new server.

## On a quiet day

### Once: the key

```bash
uv run python -m app.commands backup new-key --to /srv/fieldops/backup.key
```

A backup holds everything that the app knows about people, so it is encrypted. **Without this file nobody can ever open a backup.** Copy it to two places that are not this server, for example a password manager and a USB stick in a drawer. Never copy it next to the backups.

Then set these on the server:

| Setting | What |
|---|---|
| `BACKUP_FOLDER` | A folder for the backups of this one app |
| `BACKUP_KEY_FILE` | The key file |
| `PG_TOOLS_CONTAINER` | The name of the container of PostgreSQL. Leave it out when `pg_dump` of the same version is on the server |

Keep a copy of the other settings too, in the same password manager. They are not in a backup.

### All the time

`uv run python -m app.commands backup --watch` is a program like the workers. It makes a backup every 4 hours, reads it again to its end, and really restores one each day into a database that it deletes afterwards. A backup that fails a check does not count, and never replaces a good one.

All backups of the last 3 days stay, and after that the last one of each day for 30 days. The newest three always stay.

The folder `erasures` next to the backups has the requests of people whose data was deleted. **When you copy the backups to another place, copy it too.** Without it, a restore would bring this data back.

### Before each release

On a server, `sudo fieldops release` does this by itself ([A new version](release.md)). Elsewhere:

```bash
uv run python -m app.commands backup --before-release
uv run python -m app.commands migrate
```

`migrate` refuses without a backup of the last hour. It never goes back: when a migration fails, the database is complete at the version before it. Put the cause right and do it again, or go on with the old app.

### Twice a year

Do the second part of this guide on another computer, with the key from your password manager. That is the only way to know that you can do it.

## Something is lost

**First stop, and think.** This way back is for a lost or broken **database**. Everything since the backup will be gone. In these cases you do not need it:

| What is wrong | What to do instead |
|---|---|
| Redis is empty or gone | Start it. The app sends the lost work again after at most 40 minutes |
| Only files are gone | `uv run python -m app.commands restore files` brings back those that are missing |
| Something was deleted or changed by mistake in the app | Restore into a second, empty place, look the data up there, and enter it again |

### 1. Stop everything

Stop the API, the workers, beat, the dispatcher, and the backup program. Write down the time.

Do not delete anything. The old database and the old files may still tell you what was lost.

### 2. Make an empty place

- A new, empty database, on the same main version of PostgreSQL. Set `DATABASE_URL` to it. With Docker, a container with a new volume has one.
- A new folder. Set `STORAGE_FOLDER` to it.
- `BACKUP_FOLDER` and `BACKUP_KEY_FILE`, as before.
- The version of the app that made the backup, or a newer one. When a release has caused the loss, use the old one.

### 3. Bring it back

```bash
uv run python -m app.commands backup list
uv run python -m app.commands restore newest --empty-redis
```

Instead of `newest` you can give an ID from the list. The command checks everything first, and writes nothing when something does not fit. It never writes over a database or a file. When it breaks off before the third step, use the same command again. After that, make another empty database first.

At the end it says until when the data is there, how many files are missing, and how many deletions on request were done again. For these it needs `BACKUP_FOLDER/erasures`. When a complaint of such a person is open again, it is named there: an admin has to cancel it after step 6.

### 4. Look at it

`uv run python -m app.commands check-files` compares the database with the files. Look at the people too: **somebody who was disabled in the lost hours can sign in again.** Ask the admins before the app is open.

### 5. Let it catch up

Start the dispatcher, beat and all workers, but **not the API**. Then:

```bash
uv run python -m app.commands restore finish
```

It refuses when a deletion that somebody has asked for was not done again. Then it waits until the old work is done. Until then no email and no invitation is sent, because many of them were sent before the loss. It says what is left when it has to wait for too long. Look at `app.commands state` then.

Afterwards the admins see these emails and invitations in the app as "may have been sent already", and decide about each one.

### 6. Open the app

Start the API and the backup program. Make a backup at once: `uv run python -m app.commands backup`.

### 7. Tell people

These are gone, and somebody has to enter them again:

- complaints, notes, photos and messages of customers since the backup,
- decisions of admins, and what technicians have reported,
- people who were added, disabled, or got another role,
- entries of the audit. The audit itself says that a backup was restored, and until when the data is there.

New complaints get much higher numbers, so that no number is given twice. If a customer calls about a complaint that you cannot find, it is from the lost hours.

**What was deleted.** What the app deletes by its age is deleted again within an hour. When the backup is older than two days, the deletion stops, because it takes the gap for a wrong clock. The state then says `deletion_stopped`: read `delete-data.md`, "When it has stopped". What people have asked for was deleted again in step 3, before any program could use it.

## How long it takes

At most 6 hours of work may be lost, and the app has to be back within 4 hours. The measured times are in ADR 0016. The files take the longest: about 4 minutes for 60 GB on the same computer, and more than an hour when they come over a slow line.

**As long as the backups are on the disk of the server, they do not help when this disk or the server is lost.** A copy in another place comes with the server (Doc 12, "After development is complete").

## If the app does not run any more

A backup can be opened with only Python, the package `cryptography`, and the file `backend/app/infrastructure/backup/sealed.py`. The file explains the format.

```bash
python sealed.py backup.key 20261228T060000Z-1f3a/database.sealed database.dump
pg_restore --no-owner --dbname=another_empty_database database.dump
python sealed.py backup.key 20261228T060000Z-1f3a/contents.sealed contents.json
```

`contents.json` lists every file with its checksum. After this, the entries of the audit may not be protected, and emails can go out twice. So use it only to look at the data.
