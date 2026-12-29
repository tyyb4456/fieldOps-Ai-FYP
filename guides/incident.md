# When something bad has happened

This guide is for the bad day: somebody has seen data that is not theirs, a password is known to others, data is wrong or gone, or the assistant does things that it should not. When only something does not work, [When something is wrong](when-something-is-wrong.md) is shorter.

**This guide is not legal advice.** In many countries you must tell an authority, and sometimes the people too, within a few days. Ask a lawyer **before** real customers use the app which rules count for you, and write them into the form below.

## Who decides

**The owner decides.** Only the owner may switch the app off for longer, bring back a backup, tell customers, or say that it is over. Whoever looks after the server may do "The first 15 minutes" without asking, and tells the owner at the same time.

Fill this in before the first real customer, and print it. When the server is away, you cannot look here.

| Who | Name | Phone | When to call |
|---|---|---|---|
| Owner, decides | | | Always, at once |
| Stands in for the owner | | | When the owner does not answer for 30 minutes |
| Looks after the server | | | Always |
| Admin of each organization | | | When their people or their data are concerned |
| Lawyer, or whoever knows the rules about personal data | | | When somebody has seen personal data, on the same day |
| Provider of the server | | | When the computer itself is away |
| Clerk, Resend, provider of the model | | | When their key or their service is concerned |

## How bad is it?

| | Examples | How fast |
|---|---|---|
| **1, very bad** | Somebody has seen data of others. Somebody was on the server. A key is known to others. Data is lost. A person could get hurt because of a wrong answer | Now, also at night |
| **2, bad** | Nobody can work. The assistant does something wrong again and again | Now, during the day |
| **3, not so bad** | A part does not work, and there is another way | Today |

Not sure? Take the worse one.

## The first 15 minutes

1. **Write down the time,** and what you see. Use the form at the end.
2. **Call the owner.**
3. **Stop it from getting worse.** Choose the smallest thing that helps:

   | What is wrong | What to do |
   |---|---|
   | One person does something bad, or their account is in other hands | Ban them at Clerk: in its dashboard, under "Users". That ends their sign-in everywhere. In one organization, an admin can switch them off under Setup |
   | The assistant, or one of its tools | In `/etc/fieldops/settings.env`: `AGENTS_OFF=customer` (or `admin`, `technician`, `investigation`), or `TOOLS_OFF=create_complaint`. Several with commas. Then `sudo fieldops start`. The forms still work |
   | A key or a password | [Replace a secret](replace-a-secret.md) |
   | The new version | [`sudo fieldops back`](release.md#the-way-back) |
   | Emails go to the wrong people | `EMAIL_SENDER=off` in the settings, and `sudo fieldops start` |
   | People see data of others, and you do not know why | Close the app for everybody: `sudo fieldops compose stop proxy`. Open it again with `sudo fieldops start` |
   | Somebody is on the server who should not be | Close all ports at the provider, but do **not** switch the server off: what is in its memory would be gone |

4. **Keep what you will need later.** The logs go after 30 days, and backups too:

   ```bash
   sudo install -d -m 0700 /srv/incident
   sudo journalctl --since "2 days ago" -o json | gzip | sudo tee /srv/incident/logs.json.gz > /dev/null
   sudo fieldops backup
   sudo fieldops versions | sudo tee /srv/incident/versions.txt
   ```

   Do not delete anything, and do not "tidy up". Do not bring back a backup yet: it would write over what has happened.
5. **Now think.** The rest does not have to be fast.

## Find out what has happened

The audit says who has **changed** something, and the log says who has **looked** at something. In both, a person is an ID. `sudo fieldops psql` opens the database. Think before you type: there you may do everything.

**Who is this ID, and which ID has this person?**

```sql
SELECT id, display_name, email FROM users WHERE email = 'sara@example.com';
```

**Everything that one person has changed, or tried to:**

```sql
SELECT created_at, action, resource_type, resource_id, outcome, source
FROM audit_events WHERE actor_id = 'ID' ORDER BY created_at DESC LIMIT 200;
```

`source` says whether it was done in the app, with the assistant, or by the app itself.

**Everything that was done with one complaint:**

```sql
SELECT created_at, actor_id, action, outcome FROM audit_events
WHERE resource_id = 'ID OF THE COMPLAINT' ORDER BY created_at;
```

**Who has opened which file,** and what one person has asked for. For both `api-1` and `api-2`:

```bash
sudo fieldops logs api-1 | jq -c 'select(.message == "file opened") | {timestamp, person_id, file_id, document_id}'
sudo fieldops logs api-1 | jq -c 'select(.person_id == "ID") | {timestamp, method, route, status, complaint_id}'
```

**What the assistant has looked up or done:**

```sql
SELECT t.created_at, r.created_by_user_id, t.tool_name, t.arguments, t.status, t.error_code
FROM tool_executions t JOIN agent_runs r ON r.id = t.run_id
WHERE t.created_at > now() - interval '2 days' ORDER BY t.created_at DESC LIMIT 200;
```

**Did somebody see data of another organization?** A request for something of another organization gets 404, and that is right. It is only bad when it got 200. Take the `person_id` and the `complaint_id` of a line with status 200, and compare their organizations:

```sql
SELECT organization_id FROM organization_members WHERE user_id = 'ID';
SELECT organization_id FROM complaints WHERE id = 'ID OF THE COMPLAINT';
```

**Who was on the server?** `last`, and `sudo journalctl -u ssh --since "7 days ago"`. The audit cannot help here: whoever is root can change everything, also the audit. Compare it with an old backup.

**What we have no answer for:** which pages somebody has looked at longer than 30 days ago, and what somebody did with a copy of a backup.

## Put it right

| What | How |
|---|---|
| Data is wrong | Correct it **in the app**, so that the audit has it. Not in the database |
| Data is lost | [Backups, and the way back](restore-a-backup.md). Read "First stop, and think" first |
| Somebody was root on the server | Do not trust this server any more. Make a new one from a backup of before ("The whole server is lost"), with new secrets everywhere |
| A fault of the app | A test that shows it, then the repair, then a [new version](release.md). Only then switch an agent or a tool on again |
| The words of a person must go | [Deleting data](delete-data.md) |

The app sends no traces to a provider: tracing of the model is off. So there is nothing to delete there.

## Tell people

The owner decides who is told, what, and when. Be quick, and be honest: what has happened, whose data it was, what you have done, what they should do now, and whom they can ask. Say also what you do not know yet. Write no names of others.

## When it is over

It is over when the owner says so: the reason is known, it cannot happen again in the same way, and `sudo fieldops state` is good for a day. Within a week, sit down together and fill in the last part of the form. Do not look for somebody who is guilty, but for what would have stopped it.

## The form

Copy it for each time. No words of customers here, only IDs.

```text
What:
How bad (1, 2, 3):
Seen first (date, time, by whom):
It began (as far as we know):

Owner:                          told at:
Looks after the server:         told at:
Lawyer:                         told at:
Authority:                      told at:

What we did
Time     What                                              Who



Whose data (organizations, how many people, what kind):
Who was told, when, and how:

It was over at:
The reason:
What would have stopped it:
What we change, who does it, until when:
The test that finds it next time:
```

## Practise it

Once before the first real customer, and then once a year: choose one line of "The first 15 minutes", and do it on the server for trying things. Can you reach everybody in the list?
