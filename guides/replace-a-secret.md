# Replace a secret

This guide is for whoever looks after the server. A secret is a password or a key. Each is a file in `/etc/fieldops/secrets`.

**When:** once a year, when somebody leaves who had access to the server, and **at once** when somebody else may know one.

**When somebody else may know one,** replace it first and look for the reason afterwards. Deleting the message or the file does not make it secret again. Then go on with [When something bad has happened](incident.md).

| Secret | What somebody can do with it | How |
|---|---|---|
| Key of Clerk (`clerk_secret_key`) | Make and delete accounts of everybody | [Keys of others](#keys-of-others) |
| Key of Resend (`resend_api_key`) | Send emails with your name | [Keys of others](#keys-of-others) |
| Key of the model (`openai_api_key`) | Spend your money | [Keys of others](#keys-of-others) |
| Passwords of the database | Read and change everything, when they are on the server | [Our own passwords](#our-own-passwords) |
| Password of Redis | Disturb the work, when they are on the server | [Our own passwords](#our-own-passwords) |
| Key of the backups (`backup_key`) | Read every backup that they have | [The key of the backups](#the-key-of-the-backups) |
| Files of the certificate, with `CERTIFICATE=files` | Pretend to be your app | [The certificate](#the-certificate) |
| Your own way into the server (SSH) | Everything | [The way into the server](#the-way-into-the-server) |

`fieldops start` takes a new secret over. It replaces all programs, so the app is away for about half a minute. Nothing is lost.

## Keys of others

1. **Make a second key** at the provider. Do not delete the old one yet. At Resend, choose a key that can only send.
2. Tell the server. It asks for the key, and does not show it:

   ```bash
   sudo fieldops secret set clerk_secret_key
   sudo fieldops start
   ```

   For the others it is `resend_api_key` or `openai_api_key`.
3. **Look whether it works.** For Clerk: sign in, and open Setup. For Resend: `sudo fieldops state` some minutes after the next email. For the model: ask the assistant something.
4. **Delete the old key** at the provider. Only now nobody can use it any more.

Whoever is signed in stays signed in. The publishable key of Clerk (`pk_live_...`) is not a secret.

**When somebody else had it,** delete the old key first and then make the new one. Until step 2 is done, nobody can be invited and no email is sent, but nothing is lost. Then look at the provider what was done with it: at Clerk the list of users, at Resend the sent emails, at the provider of the model the usage.

## Our own passwords

```bash
sudo fieldops secret new database
sudo fieldops secret new redis
sudo fieldops start
```

Do the third one directly after the others: until then, new connections fail. After two minutes, `sudo fieldops state` must show no new problem. Nobody has to know these passwords, so they are not shown.

## The key of the backups

Old backups can only be opened with the old key. So the server needs both for some time.

1. Make a new key, and put it before the old one:

   ```bash
   sudo fieldops secret new backup
   sudo fieldops start
   ```

2. **Copy the file again** to your two places that are not this server, as in [step 4 of the installation](install-a-server.md#4-keep-the-key): `sudo cat /etc/fieldops/secrets/backup_key`. It has two lines with a key now. New backups use the first one.
   All files are saved once more with the new key. So the backups need that much more space for 30 days.
3. Make a backup, and look whether it can be read: `sudo fieldops backup`, and `sudo fieldops backup check`.
4. **After 30 days** the last backup with the old key is gone. Take the old key away, and copy the file once more:

   ```bash
   sudo fieldops secret forget backup
   sudo fieldops start
   ```

**When somebody else has the old key,** they can read every backup that they have a copy of. A new key does not change that. Delete the old backups wherever they are, as soon as there are new ones.

## The certificate

With `CERTIFICATE=acme` the server renews it by itself. When somebody else has had access to the server, make a new one:

```bash
sudo fieldops compose stop proxy
sudo fieldops compose rm -f proxy
sudo docker volume rm fieldops_certificates
sudo fieldops start
```

The app is away for about a minute. Let's Encrypt gives only five certificates for the same name in a week.

With `CERTIFICATE=files`, get a new one with a new key from your provider, let them take back the old one, put both files into `/etc/fieldops/certificate`, and use `sudo fieldops certificate`.

## The way into the server

Whoever may use `sudo` or Docker can read everything above. When such a person leaves:

1. Take away their account on the server, or their line in `~/.ssh/authorized_keys`.
2. Take away their access at Clerk, Resend, GitHub, the provider of the server and of the domain.
3. Then replace **all** secrets of this guide. They could have copied them.

## Write it down

| Secret | Replaced on | By whom | Next time |
|---|---|---|---|
| Key of Clerk | | | |
| Key of Resend | | | |
| Key of the model | | | |
| Passwords of the database and Redis | | | |
| Key of the backups | | | |

Never write the secret itself here.
