# The reminder run: scheduled job, timeout, and what to do when a run is stuck

> **Class: operational.** Written with #576 part c (2026-12-10) against the code, not against
> a live job: no reminder job exists on Toolforge yet. Update it when the job line, the run
> lock (`services/reminder_lock.py`) or the claim rules (`services/reminder_batch.py`) change.
> The `timeout` key and the `toolforge jobs` commands below were not checked against the live
> Toolforge tooling when this was written; check them with `toolforge jobs run --help` before
> the job line goes in.

## What the run does

`flask --app app process-reminders` (wrapper: `v2/bin/process-reminders.sh`) handles one UTC
day. It hands out the participant reminders a super admin queued for that day (admin console,
a consultation's overview, "Reminders to participants"), and only on wikis listed in
`AUTOMATED_SEND_WIKIS` (`services/reminder_wikis.py`) with a matching site-admin confirmation.
On other wikis only the manual dry run is available, from the same section or with
`--reminder N --by Username`.

Participant reminders are a dry run: the run records what it would send and calls no wiki
(`services/reminder_participant_run.py`). Nothing a stuck or killed run leaves behind can
have reached a participant.

The run does nothing, and exits 0 with a line saying so, while maintenance mode is on
(`maintenance.flag`, see `guide_deployment.md`) and while `REMINDERS_PAUSED` is set. Both are
read when the run starts.

Exit codes: `0` done, or skipped (maintenance mode, paused); `1` done, but a reminder is on a
wiki the bot does not know, or the bot was blocked; `2` refused, nothing changed (bad
arguments, or another reminder run holds the lock); `3` the run broke off (see the log).

## Confirming wiki approval (#725)

After community approval and review of its reference in `AUTOMATED_SEND_WIKIS`, the tool
operator records the site admin's decision in that deployment. Both checks are required
even for live staff trials. Changing the reference invalidates the old confirmation.
A fallback through Meta requires its own approval before any request to that wiki.

```sh
flask --app app reminder-wiki nlwiki approve --by 'Site admin name'
flask --app app reminder-wiki nlwiki revoke --by 'Site admin name'
```

These commands run in the privileged tool shell. They verify the named site admin and
record changes in the audit log. Neither command sends a message or enables a live
participant sender. After an upgrade, wait at least 24 hours from the last live email
before the first confirmation so the new rolling counter starts with an empty window.

## Delivery rules (#589)

A staff send and a participant dry run share one batch. The database lock protects the
daily limits across separate reminders for the same person. A row claim alone protects
only that row. After claiming, the batch checks permission, opt-in and expiry again
for each item before combining the remaining ones. A staff run also rechecks roles.

| Rule | Wiki-mail | Talk page |
| --- | --- | --- |
| Combine per person and UTC day | Across wikis | On each wiki separately |
| Check before writing | Account on the consultation wiki, then Meta if needed | Bot exclusion templates and the wiki’s MassMessage opt-out category |
| Limit | Global daily mail cap | Per-wiki edit spacing, including one-time notes |
| Privacy | Named consultation and contact page | Name and link only when that consultation allows it |

Keep both channels because people opt in separately. Approval controls automatic
selection and the wiki’s edit interval. A super admin’s manual trigger still uses all
the other checks. Participant sends remain dry runs. Every message includes the same
signed-in `/reminders` link without a consultation ID, user ID or token.

The console and command counts distinguish pending, combined, expired, opted-out,
limited, failed, dry-run and sent rows. A delayed mail stays separate because it can
be tried the next day only by a real sender. A refusal never triggers the one-time
note or a retry. A block stops further attempts for that channel on the answering wiki.
An unknown result consumes a slot as a precaution. Even if the consultation just
closed, that claim stays linked through its UTC day. The next run can then unlink
it under the usual retention rules.

The mail preview and batch use the smaller allowance under the UTC calendar day
and the preceding 24 hours of live mail reservations. A combined message occupies
one slot. Slots contain only an expiry and a local row key. They survive a crash,
an uncertain outcome and next-day unlinking. A definite refusal releases its slot.
The next active run clears expired reservations. This is a conservative local ceiling,
independent of how Wikimedia counts its own limit.

The footer identifies Proto and Protowikibot, links to reminder settings and gives
a public contact page for mail. If the owner designates a public bot operator,
set `REMINDERS_OPERATOR_USERNAME` to that Wikimedia username in the deployment.
The footer will link to that person's Meta-Wiki user page, including in unnamed
talk notes. Use only a name approved for this public purpose. Leave it empty
until then. An organizer cannot supply a name or replace the link destination.

## The job line

Feature PRs do not edit `jobs.yaml`: `deploy.sh` loads it on every deploy, so a line merged
there starts running at the next deploy. Add this line in a PR of its own, after
`process-reminders` has passed a dry run on Toolforge against the real database:

```yaml
- name: process-reminders
  command: ./wiki-polis/v2/bin/process-reminders.sh
  image: python3.13
  schedule: "17 6 * * *"      # once a day, 06:17 UTC; the day handled is the UTC day it starts in
  timeout: 3600               # seconds; a run still going after an hour is stopped
  emails: onfailure
```

- **Once a day.** The daily wiki-mail cap and "one message per person per day" are counted
  per UTC day, so a second run on the same day sends nothing twice; it only picks up what an
  earlier run left waiting. Early in the UTC day leaves the rest of the day for a run by hand.
- **`timeout: 3600`.** A dry run takes seconds. An hour is far above any real run and far
  below the 24 hours to the next one, so a hung run is stopped long before it could meet the
  next day's run. It is also above the 30 minutes after which an unanswered claim counts as
  stale (`STALE_CLAIM`).
- **`emails: onfailure`.** Exit codes 1, 2 and 3 and a run stopped by the timeout send a mail
  to the tool's maintainers. The command's output names reminder ids and counts, never a
  person.

## When a run is stuck

Signs: a failure mail saying "Another reminder run is in progress; nothing was handled."
(exit 2); a mail that the job was stopped by its timeout; or the admin console answering
"another reminder run is in progress" to a dry run or a run by hand for more than a few
minutes.

1. **Look.** `toolforge jobs list` and `toolforge jobs show process-reminders` say whether a
   job run is going and since when; `toolforge jobs logs process-reminders` (or the job's
   `.out` and `.err` files in the tool's home) shows what it printed. These commands do not
   see a run by hand: a run started from the admin console runs inside the web service, not
   in a job, and shows up only in the web log. So "no job is running" does not mean "no run
   is running".
2. **Stop new work.** Set `REMINDERS_PAUSED=1` (`toolforge envvars create REMINDERS_PAUSED 1`)
   so the next job run handles nothing. An environment variable reaches a process only when
   it starts: a job run that is already going does not see it, and neither does the web
   service, so runs by hand from the admin console stay possible until step 3 has restarted
   the web service.
3. **Stop what is going, and make the pause reach the web service.**
   - A job run: `toolforge jobs delete process-reminders`. That also removes the schedule;
     `toolforge jobs load ~/wiki-polis/jobs.yaml` (or the next deploy) puts it back.
   - The web service: `toolforge jobs restart webservice` after [cutover](../ops/webservice-jobs.md) or `toolforge webservice restart` on legacy tools, always, also when step 1 showed no job
     run. It ends a run by hand that may be going inside it (which step 1 cannot show), and
     the restarted service reads `REMINDERS_PAUSED`, so the admin console refuses new runs by
     hand from then on.
4. **The lock needs no clean-up.** One run at a time is kept by a MariaDB named lock,
   `proto-reminder-batch:<database name>`, held on the run's own database connection. It ends
   when that connection ends, so a stopped or killed process frees it. If runs are still
   refused while nothing is running, the connection outlived its process: on the bastion,
   `sql tools`, then `SELECT IS_USED_LOCK('proto-reminder-batch:<database name>');` gives the
   connection id holding it (NULL: free), and `KILL <id>;` ends it. Only do this when step 1
   shows no job run and step 3 has restarted the web service.
5. **What the stopped run left.** Each message is claimed, sent and saved on its own. The one
   message that was claimed and not saved is recorded as `failed` / `outcome_unknown` by the
   next run that starts 30 minutes or more after the claim, and is never sent again. Rows not
   yet claimed stay `pending`: a run later the same UTC day hands them out; after that day, on
   an approved wiki, the next run records them as `skipped_expired`. Nothing is sent twice.
6. **Start again.** Remove `REMINDERS_PAUSED` (`toolforge envvars delete REMINDERS_PAUSED`)
   and restart the web service once more (`toolforge jobs restart webservice` after [cutover](../ops/webservice-jobs.md) or `toolforge webservice restart` on legacy tools): until then the
   admin console keeps refusing runs by hand. The next scheduled run carries on by itself. To run now:
   `toolforge jobs run reminders-once --command ./wiki-polis/v2/bin/process-reminders.sh --image python3.13 --wait`.
7. **Tell the owner what happened:** the day, the exit code or the timeout, and the counts the
   command printed. The counts per reminder are also on the consultation's overview in the
   admin console.
