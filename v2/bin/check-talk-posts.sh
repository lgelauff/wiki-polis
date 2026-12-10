#!/bin/bash
# Toolforge scheduled job: check that the bot's logged talk-page posts exist on the wiki
# (#589 part b). Not in ../../jobs.yaml until the owner adds its line there. Exits non-zero
# when a post is missing or a wiki could not be read, so the job's failure email fires.
# Runs with the tool's injected envvars, like phase-scheduler.sh.
set -euo pipefail
cd "$HOME/wiki-polis/v2"
exec "$HOME/www/python/venv/bin/flask" --app app check-talk-posts
