# Deleting data

This guide is for whoever looks after the server. The first part is about data that gets old. The second part is for the day on which somebody asks for their data to be deleted.

**This guide is not legal advice.** How long you must keep something, and when you must delete it, depends on your country and your contracts. Ask a lawyer before real customers use the app.

## What is old goes by itself

| What | How long |
|---|---|
| Everything that was typed about a complaint, its photos and files, and the chats about it | 24 months after the complaint has ended (`CONTENT_RETENTION_MONTHS`) |
| Chats without a complaint | 24 months after the last message |
| Audit entries | 36 months |
| Typed reasons of audit entries | 24 months |
| Leave and sick leave | 12 months after the last day |
| Our own records, such as events that were sent | 30 days |
| Notifications, import files | 90 days, 30 days |
| Backups | 30 days (`BACKUP_KEEP_DAYS`) |

The complaint itself stays, with its number, its dates, its status, the equipment, and who did what. So lists and numbers stay right. What the customer can read about the finished job stays too.

These stay: an open complaint, however old it is, and an ended one as long as an open one belongs to it. People and customers stay until somebody asks. `uv run python -m app.commands retention list` shows all data.

### Switch it on, once

At first the app only counts, every hour, and deletes nothing.

```bash
uv run python -m app.commands retention show
```

1. **Look at the date** in the first line. When the clock is wrong, stop here and put it right.
2. **Look at the numbers.** Can they be right? For a new app nearly everything is 0.
3. Make a backup, and wait until it says that it is done.
4. Switch it on with the total from the last line:

```bash
uv run python -m app.commands retention on --total 1234
```

When the number is quite another one meanwhile, nothing happens, and you look again. `retention off` stops it at once.

With much old data, the first days have a lot to do. A run takes 4 minutes at most, once an hour.

### When it has stopped

The state shows `deletion_stopped`. It stops before it deletes anything more. `retention show` says why:

| Why | What to check |
|---|---|
| The last run was too long ago | Is the date right? Or was the server off for more than two days? |
| The clocks differ | The clock of the server of the database, and the one of the workers |
| Much more is due than on other days | What has happened 24 months ago (or 30 days, for events)? Was much data added at once? For files: do `STORAGE_FOLDER` and `DATABASE_URL` belong together? |

When everything is right, go on with `retention approve --total ...`. When you are not sure, use `retention off` and ask somebody. Data that stays some days longer is no problem. Data that is gone is.

## Somebody asks for their data to be deleted

A person turns to the company whose customer or technician they are. An admin of this company tells you. There is no button in the app, because this is rare and cannot be taken back.

### 1. Is it really this person?

The admin has to be sure who is asking. Write down who has asked, when, and which admin has confirmed it, outside of the app and without more data than you need. The law can give you a time limit for the answer.

### 2. Find them

```bash
uv run python -m app.commands erase find "sara"
```

Is it one person, or a whole customer? A customer goes with all contact persons who belong to nobody else.

### 3. Look at what would go

```bash
uv run python -m app.commands erase person ID
uv run python -m app.commands erase customer ID
```

This changes nothing. It shows the name, the numbers, what stays, and what has to be done first. For example, an admin has to finish or cancel their open complaints, and take open jobs from a technician.

### 4. Do it

The last line has the command with a code. Copy it. When something has changed meanwhile, the code no longer fits.

Afterwards it says where the name still stands. A word like "Khan" can be anybody, so it is not replaced. Look at these places in the app. In audit entries of before Part G, a name stays until they are 36 months old.

### 5. Look again on the next day

`uv run python -m app.commands erase list` must say `here: done` and `at Clerk: done`.

### 6. Tell the person

You can use this text, and change it to what is true for you:

> We have deleted your data on [date]: your name, your email address and your phone number, what you have written to us, your photos and files, your chats, and your account.
>
> Some things stay for a time or for good:
>
> - That there was a complaint, with its number, its dates and its result, but without your name and without what you have written.
> - Our record of who did what, for 36 months. It has a number instead of your name.
> - Our backups, for up to 30 days. They are encrypted. If we ever have to use one, your data is deleted again at once.
> - Emails that we have sent you, for 30 days at the company that sends them, and in your own mailbox.
>
> If somebody has written about you in other words than your name, we may not have found it.

For a technician or an admin, one more line is needed: what they have written about jobs stays, without their name, until 24 months after the end of the complaint.

If backups are kept longer (`BACKUP_KEEP_DAYS`), or have not worked for a while, the 30 days are not true. The newest three always stay.

### What goes, exactly

| Who | What goes | What stays |
|---|---|---|
| A contact person of a customer | Name, email, phone, account, invitations, chats, files, and everything that was written about the complaints that they have reported, whatever its age | The complaint without words |
| A technician or an admin | Name, email, phone, account, invitations, chats, skills, work hours, leave | What they have written about jobs, without the name, until the complaint is 24 months old |
| A customer | Name, reference, address, contact data, all complaints as above, and of the equipment the serial number, the place and the notes | Type, manufacturer and model of the equipment |

In the app they are called "Deleted person 3f2a91". The number is a part of the ID, so that two of them are not taken for one.

**A person who belongs to several organizations** is deleted only in the one that was asked (`--organization ID`). The others keep the account.

**Not in the app:** your own lists. If a CSV file or another program still has the person, the next import brings them back.

## After a restore

A backup can be older than a deletion. So each request is written into `BACKUP_FOLDER/erasures` first, only with IDs, and `restore` deletes everything again. Keep this folder together with the backups, also in a copy at another place.

When a complaint of the person is open again after the restore, the command names it. An admin cancels it, and the rest goes by itself.
