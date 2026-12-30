# ADR 0016 — Production readiness

- **Status:** Accepted (2026-12-27)
- **Date:** 2026-12-27
- **Deciders:** Project owner
- **Related docs:** Doc 03 §15; Doc 08 §14.4, §19; Doc 11; Doc 12 Phase 12; ADR 0014, ADR 0015

## Context

Phase 12 makes the app ready for real use. Some of its work needs a server, an account or money, and there is none of
them yet. The owner accepted the plan with its defaults on 2026-12-27, with one change: everything that costs money,
and the licence, waits until development is complete.

## Decision

### The plan

1. **Nine parts, A to I**, that need no server, no account and no money (Doc 12, Phase 12). What needs one of them is
   not a part. It is in the list "After development is complete" in Doc 12.
2. **The licence is decided after development.** Until then the repository has no licence file, and the app has no link
   to its source. So nobody else may use the app over a network before that decision.
3. **ClamAV** scans files on a server, in a container of its own (`clamav/clamav:1.5.5`). A file that is too big to be
   scanned counts as not scanned. (B)
4. **The processes that open a PDF get no network** on Linux. If the block does not work, the file is not opened.
   Windows has no such block, and is only for development. (B)
5. **No cloud store in this phase.** One server with one disk, and a copy of the backup somewhere else, is enough. A
   cloud store is needed when several machines share the files, or when the platform has no disk of its own. This
   replaces the earlier plan to choose one before a server is used (ADR 0015, decision 3).
6. **Limits for each person:** 300 requests and 20 searches a minute; 10 new complaints, 20 notes, and 10 cancellations
   or reopenings an hour. Without Redis the app goes on without them. (D)
7. **Audit entries cannot be changed**, also not in the database. Opening a file is written to the log with the ID of
   the person, and not to the audit. (C, E)
8. **Our own command and health check** show the state of the background work. No Prometheus and no Grafana. (E)
9. **At most 6 hours of data may be lost (RPO), and the app is back within 4 hours (RTO).** So there is a backup
   before each release, and one every 4 hours. The plan said every 6, which does not reach this (decision 66). (F)
10. **How long data is kept:** files and the text of chats 24 months after the end of the complaint, audit entries 36
    months, and logs, backups and technical records 30 days. A regular job first only shows what it would delete. (G)
11. **The pilot can start without a model.** The chat and the investigation by a model stay off for real customers until
    the evaluation with a paid model. The form is enough to report a problem.

### Part A as built

12. **Two scans in a workflow of their own** (`.github/workflows/scans.yml`): `uv audit` for Python and `npm audit` for
    both npm packages. They run for every pull request, for `main`, and every Monday, because new weak points become
    known without any change here. Both tools are built in, so there is no new package.
13. **What stops a merge:** for npm "high" and "critical". `uv audit` knows no such levels, so there everything does.
14. **An exception is only for a weak point without a fix**, with its reason beside it, and it ends by itself when there
    is a fix (`--ignore-until-fixed`). There is one: `GHSA-rr9w-vmjp-9cg9` in Pillow, in `ImageMath`, which the app does
    not use.
15. **`uv audit` is experimental**, so the version of `uv` is fixed in this workflow.
16. **`REDIS_URL` is a secret like `DATABASE_URL`**, because on a server it has a password in it.
17. **The text of an email can change between two attempts**, for example with an update of the app. Resend then refuses
    the old key. The first email may have arrived, so admins now read "it may have arrived" and not "refused", and "Send
    again" uses a new key. Before, it failed again for up to 23 hours.
18. **The documentation of Resend was compared** with the code on 2026-12-27
    ([keys](https://resend.com/docs/dashboard/emails/idempotency-keys),
    [errors](https://resend.com/docs/api-reference/errors)). A key works for 24 hours, and the name of the error for a
    request that is still being sent is right. It does not say whether an error is remembered for a key.

### Part B as built

The owner accepted the plan of this part with its defaults on 2026-12-28.

**The scanner**

19. **ClamAV is asked over a socket** with the standard library. Only the whole answer `stream: OK` is a yes. A scan has
    240 seconds for everything.
20. **`FOUND` is not always a virus.** With `AlertExceedsMax`, ClamAV also says it about a file over its limits. A virus is
    deleted, so such a file counts as "not scanned" instead.
21. **Encrypted PDFs do not pass** (`AlertEncryptedDoc`). ClamAV cannot look inside: it did not find the EICAR test file
    there, also when the PDF opens without a password and only forbids changes. A document is refused with the reason
    `password`. For files of complaints and jobs see decision 42.
22. **The settings are tried.** Without these two, ClamAV says "OK" about files that it has not looked into. So each
    worker first sends two harmless files that must not pass. If one does, the scanner counts as unavailable.
23. **Signatures older than 7 days** (`CLAMAV_MAX_SIGNATURE_DAYS`) count as no scanner, and the log warns after 3. ClamAV
    has a setting for this too, but then it does not start at all.
24. **Less memory instead of no waiting** (`ConcurrentDatabaseReload no`). See "Measured".
25. **ClamAV looks for new signature files every minute** (`SelfCheck`). At the first start they arrive while it is
    loading the old ones, and with the normal 10 minutes it would work with old ones for so long.
26. **Its port is open only to the same machine.** It has no password, and reads its own files for everybody who asks.
27. **Documents are not checked again by themselves** when the scanner was away. An admin asks for it, as before (ADR
    0014, decision 27). Files of complaints and jobs come again by themselves (ADR 0015, decision 25).

**The processes that open a PDF**

28. **A seccomp filter without a package,** for x86_64 and aarch64. It refuses new sockets, other programs, and calls that
    reach into other processes. The process then tries to make a socket. If that works, or if anything fails, the file is
    not opened. The same is true on other systems, except Windows.
29. **The worker hides itself** (`PR_SET_DUMPABLE`). Otherwise the process could read the settings of the worker in
    `/proc`, although it gets none (ADR 0014, decision 30, was not the whole truth on Linux), and use the network of the
    worker through its memory.
30. **That does not help as root,** and not for other programs of the same user. So Part I runs the workers as an ordinary
    user, and the API in a container of its own.
31. **The tests with the real ClamAV** have the marker `clamav` and a job of their own in CI, next to the long one. The
    EICAR file is in the repository only in pieces.

**Measured** on the cloud machine with 4 cores, 2026-12-28:

| What | Result |
|---|---|
| Memory of ClamAV | 1.0 GB; 1.1 GB while it loads new signatures, instead of 2.0 GB without decision 24 |
| Memory of the whole container during an update | 2.0 GB, because freshclam tries the new signatures first. The limit is 3 GB |
| Waiting while signatures are loaded | 12 to 21 seconds, and 33 with another ClamAV loading at the same time |
| Start | 13 seconds |
| A PDF of 49 MB | 7 seconds |
| A real update, from signatures of 13 December to those of 27 December | Worked, and was in use within 84 seconds after the start |

### Part C as built

The owner accepted the plan of this part with its defaults on 2026-12-28.

**Audit entries**

32. **Triggers, not rights.** The app is the owner of its tables, and on the development machine even a superuser. So
    `REVOKE` does not stop it. Two triggers (migration 0036) refuse `UPDATE`, `TRUNCATE`, and `DELETE` of young
    entries, for everybody.
33. **The way for the regular deletion is the age itself.** An entry older than 36 months can be deleted (decision 10).
    There is no secret setting that switches the protection off, because an attacker could use it too.
34. **What remains:** the owner of a table can disable its triggers. A second database user for the app, who owns
    nothing, comes with the server (Part I).
35. **A use case without an entry needs a written reason.** A test reads the code of all use cases. It found one gap: a
    workflow run that was given up had no entry. Now it has one (`workflow_run.failed`).
36. **Refused attempts are not in the audit,** because nothing has changed. They belong to the log (Part E).

**Access and tools**

37. **One matrix for all endpoints.** A new endpoint without a row fails the test. It found no wrong access.
38. **Every tool names its permission.** The tools of the customer had none. That was no hole, because the use cases check
    it, but they were offered to people without the right.
39. **Words of people are not in the record of the tools.** The search texts of six tools were kept there. Now only the
    fact that something was searched.
40. **A complaint is looked up by its exact reference.** Before, the tools read page after page of all complaints until
    they found it.
41. **`AGENTS_OFF` and `TOOLS_OFF`** are read at the start. A name that does not exist stops the start, or a typing mistake
    would leave a tool on while everybody believes that it is off. Cards that are in a chat already can still be
    confirmed: no model takes part in that, and the click checks everything again.

**Files**

42. **An encrypted PDF of a complaint or job is refused** with the reason `encrypted`, and people read what to do. This
    replaces the second half of decision 21.

### Part D as built

The owner accepted the plan of this part with its defaults on 2026-12-28.

43. **Five limits in Redis**, with the numbers of decision 6, and one Lua script for a sliding window. The time comes from
    Redis, because several servers have several clocks.
44. **The older limits stay in PostgreSQL** (messages, files, documents, imports, invitations, tokens). They count what was
    saved, so they also hold without Redis. Messages and files now lock the person first: before, two chats or two
    complaints at the same moment could go over the limit.
45. **Requests are counted right after the sign-in is checked,** and before the database is asked. So `/me` counts too.
46. **An hourly limit is taken last,** just before the commit. What fails for another reason does not count. If the commit
    itself fails, one is counted too many.
47. **The limit is a part of the unit of work,** so the form and the card in a chat cannot forget it. Commands and workers
    have none. The person of a search is in its scope, and the investigation has none.
48. **Without Redis there are no limits.** One try, 0.1 seconds for each step, then a pause of 5 seconds. A limit is a
    protection, and no reason to refuse work.
49. **Every 429 says when to try again,** in its text, its details and `Retry-After`. The web app keeps what it shows and
    does not repeat the request.
50. **The uploads of photos, files and imports look who is calling before they read the file,** as those of documents do.
    Limits for each address belong to the proxy (Part I).

**Measured** before the build: a page that is open sends 2 to 9 requests a minute. The end-to-end tests, which are quicker
than any person, came to 319. So 300 is far away for a person, also with several tabs. The end-to-end tests run
with very high limits, and one of them makes up a 429.

### Part E as built

The owner accepted the plan of this part with its defaults on 2026-12-28.

**Logs**

51. **A list of allowed fields, and not a list of forbidden ones.** Before, fields were hidden by their names, so `email`
    went through, and the number of used tokens would not have. A field for an ID holds only an ID.
52. **Nothing of a library but its message, without the values.** Celery wrote the text of an error three times, also
    with the settings of a server: `Key (email)=(...) already exists`. Its lines about tasks are off, and we write our own.
53. **The text of an error only in development.** Before, also in tests. On a server its kind and place must be enough.
54. **The server makes every request ID.** A client could write a name into it, and then it was in the log, in the messages
    to the workers, and in the audit, where nobody can delete it for 36 months.
55. **Every request line has our IDs of the person and the organization.** Whoever has the database can find the person, so
    the logs are protected and kept for 30 days. There is no address of the computer, because behind a proxy it would be
    the one of the proxy.
56. **Previews of photos count as opened files,** because they show the content. They are marked.
57. **A server logs with `INFO`,** and does not start otherwise. `DEBUG` shows too much, and with `WARNING` nobody sees who
    opened a file or was refused.
58. **The first line of a problem at once, then one every ten minutes, then one at its end.** Health checks have no lines.

**State**

59. **Signs of life in the database.** In Redis, everything would look dead when only Redis is away. Asking Celery took 5.5
    seconds with the start of the program, needs Redis, and knows nothing about beat and the dispatcher.
60. **One problem gives one alert.** Without Redis nothing is said about workers and beat, without beat nothing about the
    workers, and without a dispatcher nothing about events that wait.
61. **A command for whoever has the server, and one word for everybody.** No endpoint for admins: the state is about all
    organizations, and an admin can do nothing about a worker. The open check asks at most every 30 seconds.
62. **`due_at` of an event never moves.** `available_at` moves with each try, so an event that nobody could send for hours
    looked some seconds old.
63. **The worker that scans also says how the scanner is.** It is the only one that must reach it (decision 30).
64. **The limits are constants,** in one file, until real use shows better ones.

**Repaired on the way**

65. - The dispatcher ended at the first error of the database.
    - Workers and beat ended after 100 tries to reach Redis, about 46 minutes.
    - Four events had no receiver and waited forever.
    - A regular job that had failed once stayed failed, with a row for each run.
    - LangGraph says that it will refuse our type in checkpoints one day. Now the type is named.

**Measured** with the real programs on the cloud machine, 2026-12-28. Before, one hour without the database or Redis would
have been hundreds of lines for most programs, and the dispatcher ended at once.

| Away | API, besides a line for each request | Worker | Beat | Dispatcher |
|---|---|---|---|---|
| Redis, with 40 waiting events | 2 lines | 4 | 1 | 1 |
| Database | 3 lines | 3 for each of its processes | 1 | 1 |

After that, each of these lines comes again every ten minutes. The state needs 0.03 ms for the stalled runs among 200,000
with the new index, and 83 ms without it.

**What remained:** a worker could still end when Redis went away in the moment in which it got a task, by a fault of kombu
5.7.0. Part H has repaired this (decision 123), and Part I starts every program again that ends (decision 124).

### Part F as built

The owner accepted the plan of this part with its defaults on 2026-12-28.

**Backups**

66. **Every 4 hours, and again 15 minutes after a failure.** With one every 6 hours, up to 6 hours and some minutes are
    lost, and 12 hours when one fails. The setting takes at most 4.
67. **pg_dump, and no copy of all changes (WAL).** 6 hours are allowed. pg_dump also works on another system and with
    another image, and one snapshot has the business data and the checkpoints of the workflow at the same moment.
68. **First the database, then the files.** A file is saved with its row and never changes. The other way round, the
    newest rows would have no files.
69. **Each file is copied once** and shared by all backups. A file that the app has lost stays in them, as long as the
    database expects it.
70. **A backup counts when it was read again from the disk to its end.** Once a day and before each release it is also
    really restored, into a database that is deleted afterwards, and every table must have its rows. pg_restore alone is
    not enough: it missed 22 of 25 single changed bits, and its list was right although the end was missing.
71. **A key file, and AES-256-GCM in pieces of 1 MiB.** The server has the key, because it checks its backups. Whoever
    is on the server can read the database anyway. `cryptography` was installed already; now it is named in
    `pyproject.toml`. One small file opens a backup without the app.
72. **A program of its own.** Beat and the workers can be away exactly when a backup matters, and no worker gets the key.
73. **pg_dump runs in a second container** of the image of the server, next to it, when PostgreSQL runs in one. So the
    versions are always the same. Docker keeps no log of it, because that would be a readable copy of everything.
74. **All of 3 days stay, and then the last of each day** and those before a release, for 30 days. All of them would be
    about 250 GB for a database of 6 GB. The newest three always stay, whatever the clock says.
75. **The state has three new alerts.** Without a backup for 5 hours a warning, after 6 hours critical. Files that are
    missing are noticed while older backups still have them.

**The way back**

76. **One way: into an empty database and an empty folder.** It never writes over anything. Files come first, and the
    database in one transaction, so it can be repeated when it breaks off.
77. **Redis must be empty.** Its messages belong to a newer moment, and each would be a failed task.
78. **Emails and invitations wait until somebody finishes the restore.** Then an admin decides about each one, because it
    may have been sent before the loss. The keys at Resend do not help: a reminder that is made again has another key.
    `restore finish` first lets the regular jobs do what the lost hours would do again.
79. **The numbers of complaints jump by 1,000.** Otherwise a customer has a number in an email that later belongs to
    another complaint.
80. **The protection of the audit is switched on and tried** after each restore. A trigger that was off when the backup
    was made would stay off.
81. **Events that got lost are sent again,** also when only Redis was lost. Before, a complaint whose approval was in
    a lost message stayed "approved" for ever, and no alert spoke. For this, every event of the workflow leaves a receipt.

**Migrations**

82. **`migrate` is the only way on a server.** It wants a backup of the last hour, except for an empty database, and
    never goes back. `alembic` itself refuses to work there.
83. **At most 5 seconds for a lock.** Before there was no limit, and everybody waited behind the migration.
84. **Rules for new migrations, checked on a filled database** (Doc 03 §13). The older ones do not follow them. A new
    server runs them on an empty database, where they take 2 seconds together.
85. **`setup-checkpointer` repairs an index that broke off.** Before, it said that everything was ready.

**Measured** on the cloud machine with 4 cores, 2026-12-28, with 200,000 complaints: 6 GB, 3 million audit entries, 1
million messages, 75,000 pieces of manuals. This is about three years of a large company. The text is made up and hard to
compress, so real backups are smaller. The files were 8,000 with 350 KB each.

| What | Result |
|---|---|
| A regular backup, with every check but the restore | 42 seconds, 1.4 GB |
| The one of each day, which is also restored, with all 8,000 files new | 3 minutes 7 seconds |
| Reading a backup again to its end, with its files | 11 seconds |
| The whole way back, from the command to a database that is put right | 2 minutes 19 seconds |
| Files, back or forth | About 250 MB a second, so 60 GB in 4 minutes |
| 0038 and 0039 | 0.03 and 0.8 seconds. Neither holds a heavy lock at its end |

So the 4 hours are for people, and for bringing the files from another place.

The slowest older migrations with the same data: 0022 74 seconds, 0014 21, 0024 10, 0017 4, 0015 3. All others need
less than 2 seconds.

**What remains**

- The backups are on the disk of the server. When it is lost, everything is lost, until there is a copy in another place.
- Photos are kept at their full size, up to 10 MB. So the files will be the largest part of a restore: over a line with
  100 Mbit/s, 135 GB take 3 hours.
- After a restore, people who were disabled in the lost hours can sign in again, and deleted data is back. The guide says
  so. Part G has to write down deletions that somebody asks for.
- Nobody has tried a backup and a restore on Windows yet.

### Part G as built

The owner accepted the plan of this part with its defaults on 2026-12-28. Questions about the law are open: a lawyer
has to look at them before real customers use the app.

**What is kept**

86. **One list of all data, in the code** (`app/domain/retention/data.py`): every table and every column with text, what is
    in it about people, how long it stays, and what happens then. A test fails when one is missing. The search after a
    deletion on request reads the same list.
87. **A complaint ends when its status last became completed, cancelled or rejected** (`status_changed_at`).
    `completed_at` is wrong after a reopening that was rejected.
88. **Everything that was typed about a complaint goes with its files, after 24 months.** Decision 10 spoke only of files
    and chats, but descriptions, notes, answers, reasons and reports have words of people too. What the customer reads
    about the finished job stays. An admin has checked each line of it, and it is the history of the equipment.
89. **The complaint itself stays,** with number, dates, status, equipment, and who did what. So lists and numbers stay
    right. The rows of files are deleted with the files, so nothing is reported as missing.
90. **What is still needed is not touched:** an open complaint, an ended one while an open one belongs to it, and one that
    can still be reopened. A chat goes only 30 days after its last message. One without a complaint goes 24 months after
    it.
91. **No words of people in the audit.** An entry cannot be deleted for 36 months. So what people type as a reason is in a
    table of its own (`audit_reasons`), and the entry has only our own codes. Names and references of customers, serial
    numbers, and the kind and the dates of a leave are not in it any more. Older entries keep theirs. There are no real
    customers yet, so nobody is harmed.
92. **Agent runs, records of tools and prepared actions stay with their chat,** and not 30 days as decision 10 said. The
    messages point to them, and the chat shows them.
93. **Events go together with their receipts,** in one statement. An event of the workflow that nobody has handled stays
    while its complaint is open.
94. **The records against repeated requests stay as long as a workflow waits.** Without them, a run that waits for more than
    30 days fails with `DUPLICATE_RESOURCE` when it is woken. It was tried.
95. **Leave goes 12 months after its last day,** because it can be a sick leave.
96. **People and customers stay until somebody asks,** also when they are switched off. `retention show` counts them. For
    manuals an admin decides, as before (ADR 0014).

**The regular deletion**

97. **A switch in the database, and not a setting.** Nobody can switch it on by copying a file, and off counts at once. For
    "on" a person types the total that they have just read; it may differ a little, because every minute something gets
    old. Every organization gets an audit entry.
98. **Three things stop it, until a person approves:** more than 500 are due and that is ten times more than on any of the
    last 14 days; the last run was more than 48 hours ago; the clocks of worker and database differ by 5 minutes. For the
    app, a clock that jumps by a year looks like a year without a run. Only the clock of the database decides how old
    something is. A row that is older than its organization has a wrong date, and stays.
99. **The same lock as for backups and migrations.** So never two of them run together. It is given back explicitly, because
    PostgreSQL ends a closed connection only a moment later, and the next job would skip its turn.
100. **Small steps, for 4 minutes an hour.** Each kind gets its share of the time. Who works on a row keeps it.
101. **Files without a row go after 7 days,** when they are few: at most 100, and at most 1% of all files (but 5 are
     always few). Many of them mean that the folder belongs to another database. The folder is read first and then the
     database, so a file whose row comes at that moment stays.

**On request**

102. **A command, and no button.** It is rare and cannot be taken back. It first shows everything, and the code for "yes" is
     made from what it has shown.
103. **The rows of people and customers are emptied and not deleted,** because the audit points to them. The name becomes
     "Deleted person 3f2a91", and the address one that nobody can own. An invitation to the old address makes a new
     person.
104. **Of a contact person everything goes that was written about the complaints that they have reported,** also by others.
     **Of a technician or an admin the words about jobs stay,** without the name, until the complaint is old: they belong
     to somebody else's equipment.
105. **First outside of the database, and then in it.** The request is written next to the backups, only with IDs. If that
     does not work, nothing is deleted. The file is not encrypted, because without the database the IDs say nothing.
106. **`restore` deletes again, and not `restore finish`** as the plan of Part F thought. The workers run before `finish`. It
     checks that everything was done again, and refuses otherwise.
107. **A complaint that is open again after a restore waits.** An admin cancels it, and the regular job does the rest. Until
     then the state says `erasure_open`.
108. **The name, the address and the number are replaced in the words of others,** in every spelling with other spaces,
     signs and letter sizes. A name of one word can be anybody, so it is only shown.
109. **One person can belong to several organizations** and has one row. Only the one that was asked deletes: its records
     get an empty person of their own.
110. **At Clerk the account and the invitations are deleted** by a worker, until it has worked. In the documentation of
     Resend there is no way to delete a single email. It keeps them for 30 days, in the USA.

**Repaired on the way**

111. - A file that was deleted on purpose while a backup was made counted as lost, and the state warned for 4 hours.
     - A program that was killed while it saved a file left the first half for ever, and `check-files` did not see it.
     - The name of an import file stayed when the file was deleted.

**Measured** with the real code on the cloud machine with 4 cores, 2026-12-28, with 200,000 complaints of three years
(6 GB). Nothing had ever been deleted, so everything was due at once.

| What | Result |
|---|---|
| Counting everything (`retention show`) | 7 to 10 seconds, with 1.5 million events that are due |
| Events with their receipts | 10,700 a second; a step of 5,000 takes at most 0.7 seconds |
| Records against repeated requests | 72,000 a second |
| Audit entries, with the trigger | 35,000 a second; a step of 5,000 takes at most 0.6 seconds |
| Chats, with 10 messages each | 610 a second. Without the indexes of 0041 to 0043 it was 2.5 a second |
| Words of complaints | 35 a second, each in a transaction of its own |
| The whole backlog of three years | About 9 hourly runs, nearly all for the complaints |
| Somebody who saves something meanwhile | 1.3 milliseconds, once 0.3 seconds |
| Searching a name in all texts | 7 seconds |
| 0040 to 0043 | 0.07, 0.34, 0.30 and 0.05 seconds. Only the first holds a heavy lock, for this moment |

PostgreSQL uses the free space again, but its files do not get smaller.

**What remains**

- **The law.** How long a service company must keep something, what may stay after a request, and that Resend stores
  emails in the USA. Where Clerk stores accounts was not checked.
- What has other words for somebody than the name is not found, and neither is somebody in a photo.
- Photos are kept at full size. A photo of 5 MB is stored with 7 MB, because it is saved again in high quality. 100
  complaints a month with 2 photos each are about 35 GB in 24 months. Smaller ones are a decision of its own.
- The list of requests is on the same disk as the backups, until there is a copy in another place.
- The logs of a server are kept for 30 days only when Part I sets it up so.
- An organization that leaves cannot be deleted.

### Part H as built

The owner accepted the plan of this part with its defaults on 2026-12-28.

**Load**

112. **The goal is 200 people with the app open, and 200,000 complaints:** 95 of 100 pages within half a second. With three
     times as many people it may be slow, but nothing is lost.
113. **A load tool of our own** (`devtools/load.py`), without a new package. The time of a request starts with the click, so
     waiting in line counts. It runs by hand and not in CI, because the computers there are too different.
114. **CI counts statements instead of seconds.** Every list is asked for 2 rows and for 25, and needs the same number. This
     found two lists: the jobs of a technician with 291 statements, and the questions to a customer with 31.
115. **The made-up data is like the real one:** open jobs and reviews, equipment, and one customer with every tenth complaint.
     Before, the queues in it were empty, and the measurement was too good.
116. **Several processes, each with a port of its own, and a proxy in front.** `uvicorn --workers` shares the people out badly:
     the load was 62%, 19% and 6%. The package for a server (Part I) has to do it like this. It also needs a longer
     `--timeout-keep-alive` than the proxy: with the 5 seconds of uvicorn, some requests got no answer.
117. **10 requests at the same time for each process, and a line for the others.** After 5 seconds in it, the answer is
     `VERY_BUSY`. More at once only makes all of them slower.
118. **An open answer stays as it is.** It checks the rights five times a second (ADR 0009), and this is its price. The goal is
     reached with 24 people who chat besides the 200.

**Failures**

119. **Nobody waits for the database without an end.** PostgreSQL stops a slow statement, but not itself. So the app stops
     waiting 5 seconds later. This uses `Connection.wait` of psycopg 3.3, and a test notices when it changes.
120. **The health checks have threads of their own,** and `/health/live` needs none.
121. **A whole server for each test that breaks something,** with real programs and a PostgreSQL container of its own
     (`pgvector/pgvector:pg17`). Time does not have to pass: everything in the database becomes older instead.
122. **The bad day runs in CI for two minutes,** with another order each time. The number that repeats it is in the output.

**Repaired on the way**

123. - A worker ended itself in 6 of 120 cases when Redis was away for a moment, while it held messages. It is a fault of
       kombu 5.7. `app/workers/connection.py` prevents it, without changing the library: 0 of 164. The bad day found it.
     - An answer that was already read became an error when PostgreSQL ended just after it. The bad day found this too.
     - A file was not forced onto the disk before its row was saved. After a power cut, it could have been empty.
     - The list of all complaints read each complaint of the organization (98 milliseconds, now 9).

**What remains**

- The numbers are of one computer with everything on it. A real server is measured when there is one (Doc 12).
- The search in manuals under load. It needs the model, which is not on the computer of the tests.
- Nobody has tried the tests of failures on Windows.
- There is no alert for a slow API yet (Part I).

### Part I as built: the package

The owner accepted the plan of this part with its defaults on 2026-12-29. It has two pull requests: this one is the package,
and the second one is release and way back, the other guides, the rehearsal and the exit check.

**One server**

124. **Docker Compose and one script** (`infra/server/fieldops`). There is one way to do each thing, and tests use the same
     way. 12 containers run all the time: the proxy, two of the API, dispatcher, beat, three workers, the backups, PostgreSQL,
     Redis and ClamAV. Two more run for a moment: one puts the pages of the web app in place, and one is for commands.
125. **The images are built on the server,** from the version that lies there. An image in a public place would give out the
     app and PyMuPDF, and the licence is not decided (decision 2). Three more images are allowed:
     `python:3.13.18-slim-trixie`, `node:24.24.0-bookworm-slim` (only for building) and `nginx:1.30.9-alpine`.
126. **Nothing goes into an image but what is named** in its `.dockerignore`. `pg_dump` comes from the image of our PostgreSQL,
     so it always has its version (decision 73), and no package server of Debian is needed.
127. **Three users of the database, and none of them is a superuser.** `fieldops_owner` owns the tables: migrations and the
     way back. `fieldops_app` is all programs that keep running, and `fieldops_backup` reads everything. So the password of
     the app is no longer enough to switch off the protection of the audit (decision 34). `migrate` gives the rights anew
     each time, and a new table without rights fails a test. The superuser can sign in only inside of its container.
128. **An empty database is kept as a template,** because only a superuser may add the extension `vector`. The database of the
     app, of a restore, and of the test of a backup are copies of it. Without it no backup counted: its test failed.
129. **Each program has only its own secrets,** as files and not in the environment, which everybody can read who may look at a
     container. The worker that opens the files of strangers has no key of anybody.
130. **`start` looks first,** at the settings of one program and at its user of the database. When something is missing or weak,
     nothing starts, and it says what. `fieldops install` and `start` ask all programs before they change anything.
131. **As little as possible for each container:** an ordinary user, no rights of the system, a file system that cannot be
     changed, a limit for the memory. PostgreSQL and Redis have no way out of the server, and neither has the worker that
     opens the files of strangers.
132. **A small watchdog above each API,** which asks only `/health/live`. Docker starts a program again that has ended, and
     does nothing about one that hangs. After 30 seconds without an answer both end.
133. **ClamAV has a start script of ours.** The way of the image for ordinary users does not read our two settings, without
     which it says "OK" about files that it has not looked into (decision 22). And its container goes on when the scanner in it
     has died.

**The proxy**

134. **nginx,** because one official image has HTTPS with certificates from Let's Encrypt, limits for each address, the size
     of requests, and streams. Its part for certificates is young, so two files of your own work too.
135. **50 requests a second for each address, 200 at once, and 100 open ones.** A whole office can share one address, so this
     is only against somebody who wants to keep the app busy. Only the old kind of address (IPv4) is open: with the new one,
     Docker shows the proxy one address for everybody.
136. **Each connection to the API is used once.** On the same computer a new one costs nothing. This replaces the rule of
     decision 116 that uvicorn must wait longer than the proxy; it does that too.
137. **The proxy writes down only what it refuses itself,** with the address, for 30 days. Its other messages about errors have
     the address of a person and what they have searched for, so they are off.
138. **The pages of older versions stay for 30 days** beside the new ones. Before, somebody with an open tab would have asked
     for a file that is gone.
139. **One build of the web app for all servers.** What differs is in `/config.js`, which the server writes.
140. **A rule about scripts (CSP) is only reported** in the console of the browser, until somebody has seen the real sign-in of
     Clerk with it.

**Logs and alerts**

141. **The logs are in the journal of Linux, for 30 days.** The logs of Docker know no days, and are gone with their container
     after each release.
142. **Five new alerts:** `disk_full`, `api_silent`, `api_errors`, `api_slow` and `certificate_ends`. Each process of the API
     writes its numbers into `api_minutes` every ten seconds (migration 0045), so the state noticed for the first time that no
     API runs. Uploads and open streams do not count as slow.
143. **One version of Python,** 3.13, in `backend/.python-version`. Before, the documents said 3.12, the cloud session had
     3.13, and CI 3.14.

**Repaired on the way**

144. - The regular deletion of audit entries would have failed with the new user, and nobody would have noticed for 36
       months. It locked the rows first, and PostgreSQL wants the right to change them for that.
     - `migrate` ended with an error after a first installation that had broken off early.
     - A password of the database with a space worked for everything but the checkpoints of the workflow.
     - The bad day of Part H failed once in CI. Making everything older in the test had blocked a person. The app itself never
       did, and the test now says so.

145. **ONNX Runtime reports nothing to Microsoft.** Its official builds send events about their use by default, also on Linux
     (its `Privacy.md`). The text of a question is not in them, as far as we know, but ADR 0014 promises that nothing leaves the
     server. It is switched off before the library is loaded, in one file that everybody has to use, and in the image.

**Measured** on the cloud machine with 4 cores and 16 GB, 2026-12-29:

| What | Result |
|---|---|
| Images | Backend 1.1 GB, web app and proxy 103 MB |
| All 12 containers without work | 2.9 GB of memory. Our eight programs 1.8 GB, ClamAV 0.9 GB |
| From an empty place to a server that works, with images that are there | 1 minute, and a backup with its test some seconds later |
| A complaint from the report to the end, through the proxy | 3.3 seconds |
| A program is killed and works again | 3 to 6 seconds, ClamAV 16 |
| An API that hangs is ended and works again | 32 seconds. Until then the proxy still gives it every second request, and these people wait, 27 seconds at most. Then the other one answers them |
| Everything lost: from `fieldops restore` to an open app, with little data | About 1 minute |
| The models of the search in the container | 140 MB of memory; 20 pieces in order in 0.9 seconds |

**What remains**

- A certificate from Let's Encrypt, the sign-in of the real Clerk, a real email and a restart of the whole computer were not
  tried. They need a server (Doc 12).
- Whoever is root on the server, or may use Docker, can read and change everything, also the audit.
- The tag `pgvector/pgvector:pg17` moves. A newer image can bring a new version of `vector`. The old one goes on working,
  until somebody uses `ALTER EXTENSION vector UPDATE` in the database and in the template.

### Part I as built: release, way back, guides

The owner accepted the plan on 2026-12-29. This is the second pull request of the part, and the last work of Phase 12.

**A new version**

146. **A version is a tag of Git,** and `fieldops release VERSION` brings it. The old script on the server only gets the new
     one, and hands over to it. Only the new one knows which containers, settings and secrets the new version has. It works from
     a copy in `/etc/fieldops/next...`, so the folder of the app stays as it is until the programs are exchanged.
147. **Six steps, and nothing has changed before the fourth:** look, build, backup, database, programs, check. The settings of
     each program can only be looked at with its new image, so that comes directly after the build, and still changes nothing.
148. **Each migration after 0045 says which app works with it** (`oldest_app`, Doc 03 §13). It names the oldest one and not only
     yes or no. So a server that jumps over a version, or goes back twice, is judged rightly. The workflow, the library of its
     checkpoints, and the messages to the workers must have the same version too. Both images are asked, and the old one gets the
     question over its standard input, because it may not know it. What nobody knows is no yes.
149. **Without a way back the script says so before the backup,** asks, and stops the app for the change of the database. First
     nobody sends new work, then the workers end what is there. Then there is a **second backup**. The first one was made while
     people worked, and going back to it would lose what they did until the stop.
150. **Whoever gets work is new before whoever sends it:** the pages, the workers, the dispatcher and beat, then one API after
     the other. A worker throws a task away that it does not know. On the way back it is the other way round, and before the old
     workers come, the new ones end what is in the queues.
151. **PostgreSQL, Redis, ClamAV and the proxy are left alone** when nothing about them is new. Exchanging the proxy would send
     everybody away for some seconds.
152. **The check asks each program for a sign of life** from after the change. Docker thinks that a worker runs which ends again
     and again, or does nothing, and the alerts wait up to five minutes. Then the state after two minutes: only what is critical
     now and was not before counts. When the check fails, the old version comes back by itself.
153. **From the change of the database on, it goes to its end,** also when the connection is closed or somebody presses Ctrl+C.
     Everything that it says is in `/var/log/fieldops`. Before each step it writes down what it is doing. When the computer goes
     away in the middle, `fieldops release` with the same version goes on, and `fieldops back` goes back. `start` and `install`
     refuse until one of them was done.
154. **The last three versions stay on the server,** and what is in use. `fieldops install` no longer brings a new version to a
     server where people work: it knows none of the steps above.
155. **CI tries the real version before.** `test_release.py` installs the newest tag, or without one what was on `main` before the
     pull request, releases this version on it, and goes back, while people work. So a pull request that breaks the way back, and
     does not say so, fails.
156. **A new key for the backups** is made by `fieldops secret new backup`, and `forget backup` takes the old one away after 30
     days, not earlier. Before, somebody had to change this file by hand, and a mistake there means that no backup can be read.

157. **A restore looks first whether this version of the app can read the backup.** After `fieldops back`, or after a release that
     broke off, the newest backups can have a newer database. Before, it said so only when the app was stopped and the old
     database had another name. Now it changes nothing, and names the newest backup that fits.

**Guides**

158. **The owner decides** in an incident. Whoever looks after the server may stop something from getting worse without asking.
     `incident.md` has empty lines for names, and the owner fills them in before the first real customer. Every runbook that Doc
     11 §23 names has a place now, and tests look whether the commands and the questions to the database in the guides exist.
     CI also runs the commands of the guides word for word, from the first installation to a server that is lost and comes back
     (`test_rehearsal.py`).

**Decided afterwards**

159. **The pages come last in a release, from after Phase 13 on.** The owner accepted this on 2026-12-30. It changes decision 150,
     which holds until then. The API only gets additions, so old pages work with a new API, but a new page may need something
     that the old API does not have. Today that gap is about 40 seconds. What to build is in Doc 12, Phase 13, "After Phase 13".

**Found and repaired on the way**

- A script that puts things right after an error runs in a trap of Bash, and there a bare `return` gives back the error from
  before. So the old version came back only half. The test with a broken API found it.
- Backups that somebody had copied to a new server belonged to that person. Everything came back from them, but no new backup
  could be made. The rehearsal found it.
- With Bash 5.3, as in Ubuntu 26.04, Ctrl+C ended the program that writes the log, although it was told to ignore it. Then
  the script died in the middle of the release. CI found it, because its computers are newer. Now this program has a session of
  its own, which Ctrl+C does not reach.
- What asks the database took the answer that a person had typed for a later question. The test with typed answers found it.

**Measured** on the cloud machine with 4 cores and 16 GB, 2026-12-29, with little data, and images of which only our own code was
new:

| What | Result |
|---|---|
| A release, until everything is new | 70 seconds, of them 43 for the programs. Then 2 minutes of checking |
| People who work meanwhile, four without a pause | 259 complaints from the report to the end. None of 1,683 further requests was refused. The longest time without an answer was 0.4 seconds |
| The way back to the real version before | 65 seconds, and the check. 252 complaints, none of 1,642 requests refused, 0.3 seconds |
| A new API that does not start | Noticed after 13 seconds, and the old version runs again 40 seconds later. 53 complaints meanwhile, nobody was refused |
| A version without a way back | The app is away for about 20 seconds |
| Everything of `test_release.py` | 28 minutes |

New packages take some minutes more to build. With 200,000 complaints the backup with its
test takes 3 minutes (Part F). People notice nothing of it. But for a version without a way back, the second backup is part of
the time without the app, and there it took 42 seconds.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| `pip-audit` | Not experimental | One more package | `uv audit` is already there |
| Scans as a part of `ci.yml` | One file | The weekly run would repeat all tests | Decision 12 |
| ClamAV with its standard settings | Nothing to set | "OK" about files that it has not looked into | Decisions 20 to 22 |
| Encrypted PDFs pass | More files can be used | Nobody has looked inside | Decision 21 |
| A container or `unshare` for each PDF | Also hides files | Needs more rights for the worker, or Docker in it | Decision 28 |
| Only a warning for a weak point | Never stops work | Nobody reads it | Decision 13 |
| Prometheus and Grafana | Better pictures | Several more programs on one server | Too much for a pilot |
| Only `REVOKE` on the audit | No trigger | The app owns the table, so it does nothing | Decision 32 |
| A setting in the session that allows deleting | Any age can be deleted | Everybody with the password can set it | Decision 33 |
| Limits in PostgreSQL only | No Redis needed | A write for each request | Decision 43 |
| A fixed window of a minute or an hour | Simpler | Twice as many around its end | Decision 43 |
| Refusing everything without Redis | Nobody goes around a limit | The app would be away with Redis | Decision 48 |
| Hiding log fields by their names | Nothing to do for a new field | Finds only what somebody has thought of | Decision 51 |
| Keeping the client's request ID if its form is right | One ID across several systems | A name has the right form too | Decision 54 |
| Signs of life in Redis | End by themselves | Everything looks dead without Redis | Decision 59 |
| An endpoint for admins with the whole state | No access to the server needed | Shows one organization the work of all | Decision 61 |
| Copying all changes (WAL) | Loses minutes | Same system and version on both sides, and more parts that can fail | Decision 67 |
| A key that only the owner has | An attacker on the server cannot read old backups | The server cannot check its backups | Decision 71 |
| `gpg` or `openssl` | Known tools | Another program on every computer, and gpg keeps an agent | Decision 71 |
| A task of beat for the backup | No new program | Away together with beat or Redis | Decision 72 |
| pg_dump in the container of the server | Nothing to start | PostgreSQL is the first process there, and would look after it | Decision 73 |
| Trusting the keys of Resend after a restore | Nothing to build | They end after 24 hours, and new rows have new keys | Decision 78 |
| `EMAIL_SENDER=off` after a restore | Exists already | Easy to forget, and the emails would be lost | Decision 78 |
| A page in the app for the switch | No restart | A new table, page and permission for something rare | Decision 41 |
| AGPL-3.0 now | Settled early | Hard to take back, and open questions | Decision 2 |
| Deleting old complaints as a whole | Less data | Numbers of the past change, and the audit points to nothing | Decision 89 |
| Keeping words of people in the audit | One place | Nobody can delete them for 36 months | Decision 91 |
| A setting for the switch | Known from the others | Copied with the file, and off only after a restart | Decision 97 |
| Deleting less when the number is large | Nobody has to look | A wrong clock deletes everything, only slower | Decision 98 |
| Asking an outside clock | Finds a wrong clock at once | Another service, and none without a network | Decision 98 |
| A page for admins to delete a person | No access to the server needed | Rare, final, and easy to do by mistake | Decision 102 |
| Deleting the row of a person | Nothing is left | The audit points to it, and cannot be changed | Decision 103 |
| Requests in the database only | One place | A restore does not know the newest ones | Decision 105 |
| Requests in an encrypted file | Nobody can read or change them | An old key would be needed for ever | Decision 105 |
| k6 or Locust for the load | Known tools | Another program or package, and signing in would have to be written anyway | Decision 113 |
| A limit in seconds in CI | Finds every slow page | Fails without a reason on a busy computer | Decision 114 |
| Letting everybody wait | No error message | With 160 people, some waited 9 seconds and more, and tried again | Decision 117 |
| Reading an answer less often | Half the work | Words come in larger pieces, and the goal is reached without it | Decision 118 |
| Caddy as the proxy | Certificates are its strength | No limit for each address without building it anew | Decision 134 |
| Images from a public place | A server needs no build | Gives out the app and PyMuPDF before the licence is decided | Decision 125 |
| A cloud store or Kubernetes for one server | Known tools | More to run, and more that can fail | Decision 5 |
| Only a second user for the backups | One password less | The app would still own its tables | Decision 127 |
| Secrets in the environment | Usual | Everybody who may look at a container reads them | Decision 129 |
| A container that starts others again when they hang | Works for all | Needs the socket of Docker, and whoever has it is root | Decision 132 |
| The numbers of the API in Redis | No table | Nothing is known when Redis is away | Decision 142 |
| `git pull` and `fieldops install` for a new version | No new command | No backup, no way back, and the app is away | Decision 146 |
| Two complete servers, and the proxy changes between them | The app is never away | Twice the memory, and still one database | Too much for one server; one API after the other is enough |
| `alembic downgrade` for the way back | The database is as before | It deletes data, for example all checkpoints | Doc 03 §13 |
| A migration says only yes or no | Simpler | Wrong for whoever jumps over a version | Decision 148 |
| A release without a check of its own | Quicker | Docker thinks that a worker runs which does nothing | Decision 152 |
| Another version of kombu | Its fault may be repaired there | No newer one was tried, and it needs its own tests | Decision 123 |

## Consequences

- **Positive:** a known weak point in a package is seen within a week, and before each merge.
- **Positive:** a server can accept PDFs. A bad PDF that takes over its process has no network to send something out.
- **Negative / risks:** if `database.clamav.net` cannot be reached for 7 days, all new PDFs stay closed. ClamAV knows an encrypted PDF only when the file is built as
  usual. The process can still read files that the worker can read.
- **Negative / risks:** a new weak point can stop a pull request that did not cause it. One server means that the app is
  away when the server is.
- **Positive:** whoever gets into the app cannot remove their traces from the audit with ordinary SQL.
- **Negative / risks:** an organization or a
  person with audit entries cannot be deleted for 36 months. The matrix makes CI about a minute slower.
- **Positive:** nobody can fill the queues of the admins, or keep the search busy, by themselves.
- **Negative / risks:** who can stop Redis also stops the limits in it. A person with several accounts has several limits.
- **Positive:** one complaint can be followed through all programs, and a program that has stopped is noticed.
- **Negative / risks:** an error on a server has no text in the log, so finding its reason can take longer. Nobody is told
  of an alert until there is a check from outside. An update of Celery can bring new lines; the test with made-up people
  would find their data.
- **Positive:** a loss of the database costs hours and not everything, and the way back was tried from end to end.
- **Negative / risks:** who loses the key loses all backups. A backup needs the disk space of the database once a day.
  An admin has to look at some emails after a restore that were never sent.
- **Positive:** what is old goes by itself, and a person whose data was deleted stays deleted, also after a restore.
- **Negative / risks:** what was deleted is gone for good after 30 days. The reason of a decision is no longer beside its
  audit entry after 24 months. The old entries have names until they are 36 months old.
- **Positive:** we know how many people a server can serve, and that nothing is lost when a part of it breaks.
- **Negative / risks:** `connection.py` and `limited.py` depend on inner parts of kombu and psycopg. Their tests have to be
  green after each new version.
- **Positive:** a server is one command, and the same way is tried for every pull request. The password of the app is not
  enough to switch off the protection of the audit.
- **Negative / risks:** one server and one disk: when they are away, the app is away. Whoever is root there can do everything.
  The proxy and its certificates need a new image when nginx has a weak point, and nobody is told of that yet.
- **Positive:** a release needs one command, and people notice nothing of it. When it fails at any step, the old version runs.
- **Negative / risks:** somebody has to write `oldest_app` in each migration, and can be wrong. The rules of Doc 03 §13 and the
  test with the real version before find most of it, but only for one version back. CI needs about 25 minutes more, next to
  the others.
- **Follow-up work:** the list "After development is complete", and the risks in the exit check of Phase 12, both in Doc 12.

## Documents updated

For Part A:

- Doc 03 §15 — the store for files, and how long data is kept.
- Doc 08 §14.4 — a key that belongs to another text.
- Doc 11 §8.4, §19.3 — replacing secrets, and the scans.
- Doc 12 — the parts of Phase 12, and the list "After development is complete".
- ADR 0015 — what the documentation of Resend says.
- `README.md` — the scans.
- `00_changelog.md` — revision 2.51.

For Part B:

- Doc 03 §15 — the scanner is no longer open.
- Doc 07 §6.2 — encrypted files; attachments and scripts are removed since Part D of Phase 10.
- Doc 08 §13.3 — the time of a scan.
- Doc 11 §7.1, §9.4 — the scanner, and the block for the network.
- Doc 12 — Part B is built, and what is left before a server is used.
- `README.md`, `CLAUDE.md` — how to start ClamAV and its tests.
- `00_changelog.md` — revision 2.52.

For Part C:

- Doc 03 §12 and the files — the protection of the audit, and the new reason.
- Doc 04 §9 — permissions of the tools; a tool that does not exist is no longer named; cancelling by an admin.
- Doc 05 — the switch.
- Doc 09 §12.4 — the new reason.
- Doc 11 §6.2, §9.4, §10.4, §19.1, §19.2 — as built.
- Doc 12 — the state of the part.
- `00_changelog.md` — revision 2.53.

For Part D:

- Doc 09 §7, §26 — what a 429 says.
- Doc 11 §8.2, §10.5, §10.6, §13 — the limits. Before, §10.5 asked for a limit for each complaint too.
- Doc 12 — the state of the part.
- `README.md` — the settings.
- `00_changelog.md` — revision 2.54.

For Part E:

- Doc 03 §4.15, §7, §8 — `background_signs`, `due_at`, and the index.
- Doc 06 §16 — as built.
- Doc 08 §6.3, §12, §14.1, §15, §19 — signs of life, events without a receiver, and outages.
- Doc 09 §5 — the request ID, and the health checks.
- Doc 11 §8.3, §10.4, §16, §23, §26 — as built, and what was decided against.
- Doc 12 — the state of the part.
- `README.md`, `guides/when-something-is-wrong.md` — the state, the alerts and the logs.
- `00_changelog.md` — revision 2.55.

For Part F:

- Doc 03 §4.15, §7, §13 — `restores`, the index, and the rules for migrations.
- Doc 06 §8, §14 — lost events, and the workflow after a restore.
- Doc 08 §15, §16 — the new job, and why backups are no task.
- Doc 09 §26.3 — `unclear` for an invitation.
- Doc 11 §8.4, §9.4, §13, §15, §16.5, §17.2, §23 — the key, rows and files, backup and restore as built.
- Doc 12 — the state of the part; Phase 11 no longer asks for a cloud store.
- `README.md`, `CLAUDE.md`, `CONTRIBUTING.md`, `backend/.env.example`, `guides/restore-a-backup.md`,
  `guides/when-something-is-wrong.md`.
- `00_changelog.md` — revision 2.56.

For Part G:

- Doc 03 §4.5, §4.19, §6, §7, §12, §14, §15 — the new tables, and how long everything is kept.
- Doc 04 §5 — what happens to the sign-in of somebody whose data was deleted.
- Doc 06 §8 — how long checkpoints and the records of a workflow are kept.
- Doc 08 §13.1, §15 — the two new jobs, and the name of an import file.
- Doc 09 §10.4, §24, §26.1 — `content_deleted_at`, and what a reason is.
- Doc 10 §6.5, §17 — what a page shows when the details were deleted.
- Doc 11 §9.4, §10.4, §15.5, §16.5, §17.2, §17.5, §23, §28 — as built.
- Doc 12 — the state of the part.
- `README.md`, `CLAUDE.md`, `backend/.env.example`, the new `guides/delete-data.md`, `guides/restore-a-backup.md`,
  `guides/when-something-is-wrong.md`.
- `00_changelog.md` — revision 2.57.

For Part H:

- Doc 03 §10 — a list asks once, and the new index.
- Doc 08 §15 — a worker survives when Redis is away.
- Doc 09 §7 — `VERY_BUSY`.
- Doc 10 — what the web app does then.
- Doc 11 §14.3, §14.4 — the end of every waiting, the load, and the failures.
- Doc 12 — the state of the part.
- `README.md`, `CLAUDE.md`, `backend/.env.example`, `guides/when-something-is-wrong.md`.
- `00_changelog.md` — revision 2.58.

For Part I, the package:

- Doc 03 §4.15, §12, §13 — `api_minutes`, and the users of the database.
- Doc 08 §12 — the workers of a server.
- Doc 10 §3, §19 — one build for all servers.
- Doc 11 §7.1, §8.2, §8.4, §10.6, §16.5, §17.2, §24 — as built.
- Doc 12 — the state of the part.
- `README.md`, `CLAUDE.md`, `backend/.env.example`, the new `guides/install-a-server.md`, `guides/restore-a-backup.md`,
  `guides/when-something-is-wrong.md`.
- `00_changelog.md` — revision 2.59.

For Part I, releases and guides:

- Doc 03 §13 — `oldest_app`.
- Doc 06 §14, Doc 08 §7 — another version of the graph or of a message.
- Doc 11 §8.4, §15.4, §22, §23, §24, §26 — as built, and the definition of done point by point.
- Doc 12 — the exit check of Phase 12.
- `README.md`, `CLAUDE.md`, `CONTRIBUTING.md`, the new `guides/release.md`, `guides/replace-a-secret.md` and
  `guides/incident.md`, and `guides/install-a-server.md`, `guides/restore-a-backup.md`, `guides/when-something-is-wrong.md`.
- `00_changelog.md` — revision 2.60.
