#!/bin/bash
# Toolforge scheduled job: the daily reminder run (#576 part c).
# Hands out the participant reminders a super admin queued for today, on the wikis where the
# bot is approved for automatic sends. Dry run: nothing is sent.
# NOT registered in ../../jobs.yaml yet: the job line and the stuck-run steps are in
# ../docs/guide_reminder-run.md. Runs with the tool's injected envvars, as phase-scheduler.sh.
# Arguments are passed on to the command (for a run by hand: --reminder N --by Username).
set -euo pipefail
cd "$HOME/wiki-polis/v2"
exec "$HOME/www/python/venv/bin/flask" --app app process-reminders "$@"
