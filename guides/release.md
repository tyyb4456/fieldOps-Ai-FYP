# A new version, and the way back

This guide is for whoever brings a new version of the app to the server. A release takes about 10 minutes, and longer with much data. People can go on working meanwhile, unless the script says otherwise.

## Before

1. **Is `main` green?** On GitHub, "CI" and "Scans" of the newest commit must be green. "Release" in CI has tried this version and the way back with the version before it.
2. **When the chat is on:** the evaluation of the agents, as README says under "The chat". Not needed while the chat is off.
3. **Choose a quiet hour,** when you have time for the next hour too.
4. **When there is a server for trying things,** do all of this there first.

## Give it a name

A version is a tag of Git. On your own computer, in the folder of the repository:

```bash
git switch main
git pull
git tag v1.1.0
git push origin v1.1.0
```

`v1.1.0` is an example. The last number is for repairs, the middle one for something new, and the first one for a version without a way back. Never move a tag: a mistake gets a new number.

## Do it

On the server:

```bash
sudo fieldops release v1.1.0
```

| Step | What happens | When it does not work |
|---|---|---|
| 1. Looking | The state, the disk, the settings, and which changes of the database come | Nothing has changed. It says what to put right |
| 2. Building | The new images, on the server. Each program looks at its settings. Then it says **whether there is a way back** | Nothing has changed |
| 3. A backup | Of everything, and it is really restored once, as a test | Nothing has changed |
| 4. The database | People go on working | The old version goes on. What has changed already does not disturb it |
| 5. The programs | First the pages, then the workers, then one API after the other | The script puts the old version back |
| 6. Checking | Everybody must give a sign, the versions must be right, and after two minutes nothing new may be critical | The script puts the old version back |

From step 4 on it goes to its end, also when your connection is closed. What it said is in `/var/log/fieldops`.

People notice nothing, or wait for a moment. Somebody who writes with the assistant just then gets the answer to its end. When the proxy itself is new, the app is away for some seconds at the end.

**Afterwards:** open the app, sign in, and look at one complaint. Then `sudo fieldops state` once more after ten minutes.

### When it says that something is critical

Put it right first ([When something is wrong](when-something-is-wrong.md)). When the new version is what puts it right: `sudo fieldops release v1.1.0 --anyway`.

### When it says that there is no way back

Some changes of the database are too large for the old version, or the way of the work through the programs has changed. The script says so **before** the backup, and why. Then:

- **The app stops** during the change of the database. People see that it is not available. Choose an evening, and tell the admins before.
- It asks you to write `stop the app`. Everything else changes nothing.
- After the stop it makes a second backup, so nothing is lost when you need it.

## The way back

Something is wrong with the new version, and you want the old one:

```bash
sudo fieldops back
```

It takes about four minutes, and people can go on working. The programs are the old ones again. **The database stays as it is,** also with everything that people have done since then. The script first looks whether the old version works with it. If not, it says so and changes nothing: see the next part.

`sudo fieldops versions` shows which version runs, and which ones are kept. The last three stay on the server. Once more `fieldops back` goes one version further back, when the database allows it.

To go on again: `sudo fieldops release` with the same version, or better with one that is repaired.

## When there is no way back

You need the old version, and `fieldops back` says that there is no way. There are two ways:

**1. Forward.** Repair the fault, give it a new version, and release it. This is nearly always the better way, because nothing is lost. When only an agent or a tool does something wrong, switch it off instead: [When something bad has happened](incident.md).

**2. The old version with a backup from before.** Everything that people have done since then is lost. Read "First stop, and think" in [Backups, and the way back](restore-a-backup.md) before.

```bash
sudo git -C /opt/fieldops checkout v1.0.0
sudo fieldops restore
```

It shows all backups. Those of the new version are "too new for this version of the app", because the old one cannot read their database. When the newest one is too new, it changes nothing, and names the newest one that fits. Then use the second line once more with this ID: `sudo fieldops restore ID`. When the script had said before the release that the app stops, this backup was made after the stop, and nothing between is missing.

## When it breaks off

For example, the server has lost its power in the middle. Then `sudo fieldops state` and `sudo fieldops versions` say that a change broke off, and `fieldops start` refuses.

| You want | Command |
|---|---|
| The new version | The same command again: `sudo fieldops release v1.1.0`. It goes on where it was |
| The old version | `sudo fieldops back` |

Both can be used again and again. When the script says that **the app is stopped**, "When there is no way back" is your part.

| It says | What to do |
|---|---|
| "Somebody has changed files in /opt/fieldops" | `sudo git -C /opt/fieldops diff` shows them. Nobody should change them there. `sudo git -C /opt/fieldops checkout .` takes it back |
| "Another 'fieldops' is at work" | Somebody else does something, or a release goes on without its window. `ls -t /var/log/fieldops` shows its log |
| "a tag there has moved" | Somebody has given the same name to two versions. Give it a new one |
| "The database could not be changed" | Mostly a backup or a long question was in the way. Do it again in some minutes. If it says "A migration failed", it is a fault of the new version: report it |
| "Without a backup there is no release" | `backup_old` in [When something is wrong](when-something-is-wrong.md) |
| "The proxy does not lead to the app", "Not seen for ... seconds" | A fault of the new version. The old one is back. Keep the log in `/var/log/fieldops`, and report it |
| "Git does not know it", for the version that runs | The server was installed from files that somebody has changed. Install it from a real version: [Install a server](install-a-server.md), "1. Get the app" |

## Only the settings have changed

No release is needed: `sudo fieldops start`. It looks at all settings first.
