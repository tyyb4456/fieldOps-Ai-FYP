# When something is wrong

This guide is for whoever looks after the server. It says what each alert of the state means, and what to do first. The detailed instructions for a server come with the package for it (Phase 12, Part I).

## Look at the state

In `backend/`, on the server:

```bash
uv run python -m app.commands state
```

| It ends with | Meaning |
|---|---|
| 0, `ok` | Everything works |
| 3, `warning` | Look at it today |
| 4, `critical` | Work has stopped. Look at it now |
| 1 or 2 | The command itself did not work |

With `--json` it is for programs. From outside, `GET /health/background` gives only the one word, and `503` when it is `critical`. That answer can be 30 seconds old.

The state shows one alert for one problem. For example, without Redis it says nothing about the workers, because nobody can know. **After a start or a repair, wait two minutes** and look again.

**No alert** is given for normal waiting: an event for a later time, a workflow that waits for a person, and what is switched off. The command shows these as information.

Nothing is lost while something is away. The work waits in the database and goes on by itself. When Redis has lost its messages, a regular job sends them again after at most 40 minutes. Only when the database or the files themselves are lost, `restore-a-backup.md` is the way.

## The app is slow, or says that many people use it

There is no alert for this yet. People see "Many people are using the app right now", or wait for seconds.

1. **Is it the number of people?** Look at the load of the processors (`top`, or the Task Manager). One process of the API can use one processor, and serves about 100 people who have the app open. Start one more process, each with a port of its own, and let the proxy share the requests out. Not `uvicorn --workers`: there one process gets nearly everybody.
2. **Is it one page?** The log has a line for each request with `route` and `duration_ms`. When always the same route is slow, that is a fault of the app. Report it with the route.
3. **Is it the chat?** Eight answers for each process are written at the same time, and the others wait in line. `AGENTS_OFF` in the README switches the assistant off, and the forms still work.
4. **Is it the database?** When requests end with 503 and the log says "requests get no answer from the database", go on with `database_away`.

Restarting does not help against too many people. `GET /health/live` answers at once also with much to do, so a watchdog may restart the API only when this check fails.

## The alerts

### `database_away`

Critical, at once.

**What it means.** Nobody can work. The app answers with 503.

**Do first.** See whether PostgreSQL runs and whether its disk is full. The programs of the app need no restart: they come back with the database.

**It is over when** the state shows other things again.

### `redis_away`

Critical, at once.

**What it means.** People can go on working, and their changes are saved. But no worker gets a task: no complaint goes on after a decision, and no email or invitation is sent. The limits for one person in Redis do not count.

**Do first.** Start Redis, and look at its log and its memory. Workers, beat and dispatcher try again by themselves. Rarely, a worker ends in the moment when Redis goes away. Then start it again.

**It is over when** the alert is gone. Events that waited are sent within a minute. What was already on its way to a worker is sent again after at most 40 minutes, also when Redis has forgotten everything. Then look at `queue_without_worker` and `beat_silent` after two minutes.

### `not_known`

Warning.

**What it means.** The database answers, but one question took longer than 2 seconds. It is slow or very busy.

**Do first.** Run the command again. If it stays, look for a statement that runs for long: `SELECT pid, now() - query_start AS age, state FROM pg_stat_activity ORDER BY age DESC NULLS LAST LIMIT 5;`

**It is over when** every question has an answer again.

### `dispatcher_silent`

Critical after 2 minutes.

**What it means.** The program `dispatch-outbox --watch` does not run, or it hangs. Saved events go to nobody, so everything in the background stops.

**Do first.** Start it again. Read the last lines of its log: "the program ended with an error" names the kind of the error and the place in the code.

**It is over when** the dispatcher was seen some seconds ago.

### `beat_silent`

Critical after 3 minutes.

**What it means.** Beat starts the regular jobs, and does not run or hangs. Nobody looks after forgotten work, and complaints are not closed by themselves. New events still go on.

**Do first.** Start it again. Only one beat may run.

**It is over when** beat was seen less than two minutes ago.

### `queue_without_worker`

Critical after 5 minutes. For `ingestion` a warning after 12 minutes, and critical after 30: its worker does one job at a time, and one can take ten minutes.

**What it means.** Nobody works on this queue.

| Queue | What stops |
|---|---|
| `workflow` | Complaints do not go on after a decision |
| `notifications` | Emails and invitations |
| `general` | Imports and the regular jobs |
| `ingestion` | Documents of the knowledge base, and the scan of PDFs |

The state does not see that one of *two* workers for the same queue has stopped.

**Do first.** Start the worker for this queue again (README, "Background work"). If it stops again, look at its log and at the memory of the server.

**It is over when** the worker was seen less than two minutes ago.

### `events_wait`

Warning after 5 minutes, critical after 30.

**What it means.** The dispatcher runs, but some events that are due do not get away. Either there are very many, or a few fail again and again.

**Do first.** Look for "outbox event was not handled" in the log of the dispatcher. If there are only very many, wait and see whether the number goes down.

**It is over when** the oldest event is younger than 5 minutes.

### `workflow_given_up`

Critical, at once.

**What it means.** The way of a complaint has stopped, and nobody will try again. A person has to decide.

**Do first.** `uv run python -m app.commands workflows stalled` shows the run and the kind of the error. When the cause is gone, for example after an update, send it on: `workflows recover <run id> --reason "..."`. When the complaint does not need it any more: `workflows dismiss-failure <failure id> --reason "..."`. Write no names into the reason: it is kept in the audit for 36 months.

**It is over when** there is no open failure of a workflow.

### `workflow_stalled`

Warning after 10 minutes.

**What it means.** A run should go on by itself and does not. The app tries it three times by itself, and then gives it up.

**Do first.** See whether the worker for `workflow` is very busy. Otherwise wait: it goes on, or it becomes `workflow_given_up`.

**It is over when** the run goes on.

### `tasks_failed`

Warning from 1, critical from 10.

**What it means.** A task has given up. The state names the task.

**Do first.** `uv run python -m app.commands workflows stalled` shows the failures with their IDs. Search for the ID of the event in the log of the workers. When the cause is gone: `workflows retry-event <event id> --reason "..."`. When nobody needs it: `workflows dismiss-failure <failure id> --reason "..."`. A failure of a regular job goes away by itself after its next good run.

**It is over when** there is no open failure.

### `regular_job_late`

Warning after three missed runs: 5 minutes, 30 minutes or 3 hours, as often as the job runs.

**What it means.** Beat and the worker run, but this one job has no good end.

**Do first.** Search for the name of the job in the log of the worker.

**It is over when** the job has worked once.

### `work_hangs`

Warning: imports after 30 minutes, documents after 1 hour, emails, invitations and the scan of PDFs after 2 hours. An email also when it waits for more than a day.

**What it means.** The programs run, but this work has no end and no planned next try. A regular job asks for it again every 10 minutes, and that did not help.

**Do first.** Look at `tasks_failed`, and search the log of the workers for "gave up" and "failed". For emails and invitations, see whether Resend or Clerk has a problem.

**It is over when** the work is done, or an admin has cancelled it in the app.

### `emails_refused`

Warning from 5 in one hour.

**What it means.** The provider of the emails does not take them, often because of the key, the domain, or a limit of the account.

**Do first.** Search for "resend refused a request" in the log. It has the name of the error. When it is put right, admins can send these emails again in the app.

**It is over when** fewer than 5 have failed in the last hour.

### `scanner_away`

Warning after 12 minutes.

**What it means.** ClamAV does not answer. New PDFs and documents stay closed until it does. No file passes without a scan.

**Do first.** Start its container again, and see whether it has 3 GB of memory. It needs up to a minute to start.

**It is over when** the scanner was seen again. PDFs of complaints and jobs are scanned then by themselves. For a document, an admin asks for the check again.

### `signatures_old`

Warning after 3 days, critical after 7.

**What it means.** ClamAV gets no new signatures. After 7 days (`CLAMAV_MAX_SIGNATURE_DAYS`), no file passes any more.

**Do first.** See whether the server can reach `database.clamav.net`, and read what freshclam says in the log of the container.

**It is over when** the signatures are younger than 3 days.

### `backup_old`

Warning when the data in the newest backup is older than 5 hours, critical after 6 hours or when there is none. With "restore test" a warning when no backup was restored as a test for 2 days.

**What it means.** When something is lost now, more than 6 hours of work are gone. The text says why the last try did not work.

**Do first.** See whether the program `backup --watch` runs. Then make one by hand and read what it says: `uv run python -m app.commands backup`. A full disk: delete what nobody needs, and never a backup by hand. The key: see whether `BACKUP_KEY_FILE` is there. For "restore test": the server needs free space for a second database, and the user of the database the right to make one.

**It is over when** there is a new backup. It is there only after it was checked.

### `files_missing`

Warning from 1.

**What it means.** The database expects files that are gone, or that have another content. People see "This item was not found".

**Do first.** `uv run python -m app.commands check-files --read-all` shows which. The newest backup still has them: `uv run python -m app.commands restore files` brings back only these, and changes nothing else. Then find out who deletes files in `STORAGE_FOLDER`.

**It is over when** `check-files` finds nothing, or after the next backup.

### `restore_open`

Warning after 10 minutes, critical after 4 hours.

**What it means.** The database was brought back from a backup, and nobody has finished it. No email and no invitation is sent.

**Do first.** `guides/restore-a-backup.md`, from step 5 on.

**It is over when** `restore finish` has worked.

### `deletion_stopped`

Warning, at once.

**What it means.** Old data is no longer deleted, because something looks wrong: the clock, or a number that is suddenly much larger. It stops before it deletes anything more, and nobody who works in the app notices it.

**Do first.** `uv run python -m app.commands retention show`. It says why, and which date and which numbers it sees. `delete-data.md`, "When it has stopped", says what to check. Then `retention approve`, or `retention off`.

**It is over when** the next hourly run has worked.

### `erasure_open`

Warning after 1 hour, critical after 3 days.

**What it means.** Somebody has asked for the deletion of their data, and a part of it is still there. It was promised to them.

**Do first.** `uv run python -m app.commands erase list` shows which part.

- `at Clerk: OPEN`: Clerk did not answer, or `CLERK_SECRET_KEY` is missing. It is tried again every 10 minutes. You can also delete the account in the dashboard of Clerk by hand.
- `here: OPEN`: a complaint of this person is open again after a restore. `erase person ID` names it. An admin has to cancel it in the app, and then the rest goes by itself.

**It is over when** both parts say `done`.

## Look into the logs

Every program writes one line of JSON for each thing that happens, to its standard output. There are no names, texts, file names or addresses in it, only IDs. The text of an error is not in it either, only its kind and the place in the code.

The IDs of a person can be looked up in the database. So the logs are only for people who look after the server.

**Follow one request.** Every answer of the app has the header `X-Request-ID`. The same ID is in the lines of the dispatcher and the workers:

```bash
jq -c 'select(.request_id == "req_...")' api.log dispatcher.log worker.log
```

**Follow one complaint** from the click to the end. Each person who does something has a request of their own, and the ID of the complaint joins them:

```bash
jq -c 'select(.complaint_id == "...")' api.log dispatcher.log worker.log
```

The line of the request that made the complaint does not know its ID yet. The next line, of the dispatcher, has both IDs.

**Who opened a file:**

```bash
jq -c 'select(.message == "file opened") | {timestamp, person_id, file_id, document_id, preview}' api.log
```

**Count what was refused,** for each person:

```bash
jq -r 'select(.status == 401 or .status == 403 or .status == 404 or .status == 429)
       | [.status, .error_code, .person_id // "nobody"] | @tsv' api.log | sort | uniq -c | sort -rn | head
```

Look closer when one person has more than 20 lines with 403 or 404 in an hour, or when "nobody" has many hundreds of 401. One person can have some: a link that is old, or a page that was open for too long. If an account may be in other hands, disable the person in the app first, and look at the audit afterwards.
