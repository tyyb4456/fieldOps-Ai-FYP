# Install a server

This guide is for whoever sets up the server for FieldOps AI. It takes about an hour, and most of it is waiting for others: the address, and the accounts.

**Real customers must not use the app before the points marked with \* in Doc 12, "After development is complete", are done.** For example the licence, and questions for a lawyer. Until then use it with made-up data, and set `APP_ENV=staging`.

## What you need

| What | How much |
|---|---|
| A computer with Linux and systemd, for example Ubuntu 24.04 or Debian 13. Only for this app | 4 processors, 8 GB of memory (16 GB for 200 people), 160 GB of disk |
| Docker, with the plugin `compose` ([how to install it](https://docs.docker.com/engine/install/)) | The newest one |
| `git` and `jq` | `sudo apt install git jq`. `jq` is for reading the logs |
| A name such as `app.example.com` that leads to this computer | An A record. **No AAAA record**: with the new kind of address, everybody would share one limit |
| Ports 80 and 443 open for everybody, and the port for SSH only for you | All other ports stay closed |
| An account at [Clerk](https://clerk.com), with an instance for production | README, "Sign-in with Clerk", has its settings |
| Only when the app should send emails: an account at [Resend](https://resend.com) and a verified domain | README, "Emails about notifications" |

Whoever may use `sudo` or Docker on this computer can read and change everything, also the passwords. Give it to as few people as possible.

## 1. Get the app

```bash
sudo git clone https://github.com/tyyb4456/fieldOps-Ai-FYP.git /opt/fieldops
sudo git -C /opt/fieldops checkout v1.0.0
sudo ln -s /opt/fieldops/infra/server/fieldops /usr/local/bin/fieldops
```

Instead of `v1.0.0`, take the newest version: `sudo git -C /opt/fieldops tag --sort=-creatordate | head -n 1` shows it. How to make one is in [A new version](release.md#give-it-a-name).

From now on there is one command for everything: `sudo fieldops`. Without more words it shows what it can do.

## 2. The settings

```bash
sudo fieldops install
```

The first time, it only makes the file `/etc/fieldops/settings.env` and says so. Open it, for example with `sudo nano /etc/fieldops/settings.env`, and fill in the first part:

| Setting | What |
|---|---|
| `DOMAIN` | The name of the app, without `https://` |
| `CLERK_ISSUER` | At Clerk: "Frontend API URL". It begins with `https://` |
| `CLERK_PUBLISHABLE_KEY` | At Clerk. It begins with `pk_live_` |
| `CERTIFICATE` | `acme`: the server gets a certificate from Let's Encrypt and renews it. `files`: you have one of your own, and put `fullchain.pem` and `privkey.pem` into `/etc/fieldops/certificate` |
| `ACME_EMAIL` | For `acme`: who hears about problems with it |

The rest can stay as it is. **No secret belongs in this file.**

## 3. Install

```bash
sudo fieldops install
```

It asks for the secret key of Clerk (`sk_live_...`). What you type is not shown. Everything else it makes itself: the passwords, the images, the database, and a key for the backups. It takes about ten minutes.

When something is missing or too weak, it says what, and starts nothing. Put it right, and use the same command again. That is always safe: it goes on where it was, and changes no password.

At the end it shows the state. The first two minutes it can still say `critical`: wait, and look again with `sudo fieldops state`. It should say `ok`, or a warning that you understand.

## 4. Keep the key

**Do this now.** The key opens the backups, and without it nobody can ever open one:

```bash
sudo cat /etc/fieldops/secrets/backup_key
sudo cat /etc/fieldops/settings.env
```

Copy both to two places that are not this computer, for example a password manager and a USB stick in a drawer.

The backups are in `/srv/fieldops/backups`, on the same disk as everything else. **When this disk is lost, everything is lost.** Copy the whole folder to another place every day, also the folder `erasures` in it.

## 5. The first organization

This sends a real invitation by email:

```bash
sudo fieldops run create-organization --name "Acme Service" --admin-name "Sara Khan" --admin-email sara@example.com --time-zone Asia/Karachi
```

Open `https://` and your name in a browser. The page for signing in must come, without a warning. The admin opens the link in the email and signs up. How they go on is in [Set up your organization](set-up-your-organization.md).

## 6. Switch on the deletion of old data

At first the app only counts what is old. Somebody has to decide about it once:

```bash
sudo fieldops run retention show
sudo fieldops run retention on --total 0
```

Read [Deleting data](delete-data.md) first. The number is the one of the last line of `show`, and 0 on a new server.

## 7. Try it once

1. **Restart the computer:** `sudo reboot`. After three minutes, `sudo fieldops state` must show no new problem, and the app must open.
2. **Look at the backups:** `sudo fieldops backup list`. The first one "was restored in a test".
3. **Bring everything back once,** on another computer, with the key from step 4: [Backups, and the way back](restore-a-backup.md). Only then you know that you can.

## From now on

| When | What |
|---|---|
| Every day | `sudo fieldops state`. Nobody tells you about a problem yet. Or let a service from outside ask `https://YOUR-NAME/health/background` every five minutes: it answers with 503 when something is critical |
| Something is wrong | [When something is wrong](when-something-is-wrong.md) |
| Something bad has happened, for example somebody has seen data of others | [When something bad has happened](incident.md). Fill in its list of names **now** |
| There is a new version | [`sudo fieldops release`](release.md). Never use `git pull` here |
| Every year, or when somebody leaves | [Replace the secrets](replace-a-secret.md) |
| Every week | The updates of Linux. `sudo apt upgrade` may restart Docker, and the app comes back by itself |
| After a change in `settings.env` | `sudo fieldops start` |

The logs of all programs are in the journal of Linux for 30 days: `sudo fieldops logs api-1`.

## Where everything is

| What | Where |
|---|---|
| Settings and secrets | `/etc/fieldops` |
| Backups | `/srv/fieldops/backups` |
| Database, files, signatures, models, certificates | Volumes of Docker with the names `fieldops_...`. Never change files in them by hand |
| Logs | The journal of Linux. What a release has said is in `/var/log/fieldops` |
| The app itself | The images `fieldops-app` and `fieldops-web`, and `/opt/fieldops` |

**Take it away again:** `sudo fieldops compose --profile by-hand down -v` deletes everything but the settings and the backups. There is no way back but a backup.
