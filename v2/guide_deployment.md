# Deployment Guide

For each tool, check whether `~/.wiki-polis-jobs-webservice` exists first.
Follow [Webservice jobs](ops/webservice-jobs.md) for staging cutover, the
replacement template, logs, status, resource limits and rollback. Existing
tools use their original service until the owner completes the cutover.
The interactive Python debug shell is still needed for initial setup.

wiki-polis v2 runs as two separate services:

```
Browser → Toolforge (wiki-polis Flask app) → Cloud VPS (Particiapi + Polis + Postgres)
               ↑ Wikimedia OAuth                      ↑ internal only, not public
```

- **Toolforge** hosts the Flask app at `wiki-polis.toolforge.org`
- **Cloud VPS** (WMCS or any ~$6/mo VPS) runs the Particiapi/Polis Docker stack
- Particiapi is never exposed publicly — Flask proxies to it over the internal network

> This guide covers **first-time provisioning**. For day-2 operations (monitoring,
> backups/restore, logs, staging, secrets rotation, outages), see the operator runbook:
> [`guide_runbook.md`](guide_runbook.md).

---

## Part 1 — Cloud VPS: Particiapi + Polis backend

### Server requirements

| | Minimum | Recommended |
|---|---|---|
| **CPU** | 2 vCPU | 4 vCPU |
| **RAM** | 4 GB | 8 GB |
| **Disk** | 20 GB SSD | 40 GB SSD |
| **OS** | Ubuntu 22.04 LTS | Ubuntu 24.04 LTS |
| **Docker** | 24+ | latest |
| **Network** | Outbound internet | + static IP or hostname |

Polis (Node.js) and Particiapi (Python/Flask) each run as Docker containers alongside PostgreSQL. The 4 GB minimum is tight — allocate swap if RAM is limited.

The VPS does **not** need a public-facing port for Particiapi. Only the Flask app on Toolforge needs to reach it (port 8000), so a firewall rule allowing only Toolforge's egress IPs is sufficient.

### Provision

Request a WMCS Cloud VPS project at https://horizon.wikimedia.org, or use any VPS provider. A small instance (2 vCPU, 4 GB RAM) is enough for a pilot.

#### Provisioning in WMCS Horizon (step by step)

1. Go to https://horizon.wikimedia.org and select your project (e.g. `wiki-polis-backend`)
2. **Launch instance**: Compute → Instances → Launch Instance
   - **Instance Name**: `wiki-polis-backend`
   - **Description**: `wiki-polis Particiapi/Polis backend` (optional but useful)
   - **Source**: `Debian 12 Bookworm` (do not use Debian 13 Trixie — still testing; avoid Fedora, CoreOS, Magnum)
   - **Flavor**: `g4.cores2.ram4.disk20` (2 vCPU, 4 GB RAM, 20 GB disk)
   - **Networks / Network Ports / Security Groups / Configuration / Server Groups / Scheduler Hints / Metadata**: leave all as default
   - **Key Pair**: leave as default (WMCS managed instances use LDAP, not Horizon keys — see SSH section below)
3. **Note the private IP**: shown in Compute → Instances. This is the internal OpenStack IP used for Toolforge → Particiapi traffic. It is fixed for the lifetime of the instance.

> **Floating IP**: WMCS quotas are limited. A floating IP is not needed — use the ProxyJump config below instead.

#### Security group (after Docker stack is running)

In Horizon → Network → Security Groups → **Manage Rules** on the default group → **Add Rule** (repeat for each rule below):

| Port | Purpose | CIDR | Description |
|---|---|---|---|
| 8000 | Particiapi — participant voting | `172.16.0.0/17` | Allow Toolforge pods to reach Particiapi |
| 8001 | Polis server — conversation creation | `172.16.0.0/17` | Allow Toolforge pods to create Polis conversations |
| 5432 | Postgres — admin stats | `172.16.0.0/17` | Allow Toolforge pods to query Polis DB directly (needed for moderation view) |

`172.16.0.0/17` covers all WMCS internal traffic (Toolforge workers, Cloud VPS instances). The full Toolforge worker list is at `https://tools-static.wmflabs.org/admin/meta/worker-ips.json` — 77 individual IPs, too many for per-IP rules.

> **Port 8001 surface:** port 8001 exposes the Polis HTTP API. The CIDR restricts it to Toolforge pods. Protect further with `POLIS_ADMIN_PASSWORD` strength and by not exposing the Polis admin UI to the public internet.

> **Note:** Instance snapshots are blocked by WMCS policy (`os_compute_api:servers:create_image` — HTTP 403). Use pg_dump for backups instead.

#### SSH key setup (one-time)

WMCS Cloud VPS instances use **LDAP-managed SSH keys**, not Horizon Key Pairs. You must upload your public key to the Wikimedia Identity Management system:

1. Go to https://idm.wikimedia.org/keymanagement/ and upload your public key (`~/.ssh/<your-vps-key>.pub`)
2. Your SSH username is the **"SSH access (shell) username"** shown at idm.wikimedia.org — note it down

#### SSH config

Add to `~/.ssh/config` on your local machine:

```
Host wiki-polis-vps
    HostName wiki-polis-backend.wiki-polis-backend.eqiad1.wikimedia.cloud
    User <your-shell-username>
    IdentityFile ~/.ssh/<your-vps-key>
    ProxyJump <your-shell-username>@bastion.wmcloud.org
```

Then connect with:

```bash
ssh wiki-polis-vps
```

On first connect, accept the host fingerprint prompt — SSH will save it to `~/.ssh/known_hosts` for future verification. The fingerprint itself is safe to store.

### Install Docker

```bash
sudo apt update && sudo apt install -y docker.io docker-compose
sudo usermod -aG docker $USER && newgrp docker
sudo systemctl enable docker
```

> Note: Debian 12 repos provide `docker-compose` (standalone v1) and `docker.io` as separate packages. `docker-compose-plugin` is not available. Use `docker-compose` (with hyphen) instead of `docker compose` (with space).

### Deploy particiapp-docker

```bash
git clone --recurse-submodules \
  https://gitlab.com/particiapp/particiapp-docker.git
cd particiapp-docker
cp env .env
mkdir -p ~/particiapp-data/postgresql-data ~/particiapp-data/postgres-backups
nano .env
```

Set these values in `.env` (replace `<private-ip>` with the VM's internal IP from `hostname -I`):

```
DATA_DIR=/home/<your-username>/particiapp-data
PARTICIAPI_DIR=/home/<your-username>/particiapp-docker
POSTGRES_PASSWORD=<strong-random-password>
POLIS_SERVER_NAME=polis.internal
PARTICIAPI_HOSTNAME=particiapi
PARTICIAPI_DOMAINNAME=internal
PARTICIAPI_SECRET_KEY=<strong-random-secret>
PARTICIAPI_CORS_ORIGINS=https://wiki-polis.toolforge.org
PARTICIAPI_IDP_API_BASE_URL=
PARTICIAPI_IDP_CLIENT_ID=
PARTICIAPI_IDP_CLIENT_SECRET=
PARTICIAPI_AUTHENTICATION_DISABLED=True
BIND_ADDRESS=<private-ip>
```

Notes:
- `DATA_DIR` — persistent postgres data; survives container restarts
- `PARTICIAPI_DIR` — the cloned repo root (needed for the schema.sql submodule)
- `BIND_ADDRESS` — private IP only; do **not** use `0.0.0.0`
- IDP fields can be left empty when `PARTICIAPI_AUTHENTICATION_DISABLED=True`
- `restart: always` is already set on all services — do not modify it
- The container-internal Particiapi port is 5000, mapped to host port 8000

**Expose Postgres to Toolforge** (required for the admin moderation view): in `docker-compose.yaml`, add a `ports` entry to the `postgres` service:

```yaml
ports:
  - "<private-ip>:5432:5432"
```

This binds Postgres only to the private IP, not publicly.

Pre-seed the Polis schema volume before first start:

```bash
docker run --rm -v particiapp-docker_polis-schemas:/data \
  registry.gitlab.com/particiapp/polis/server:latest \
  cp -r /app/postgres/migrations/. /data/
```

> The volume name uses the compose project name as prefix. With no `-p` flag the project defaults to the directory name (`particiapp-docker`), giving `particiapp-docker_polis-schemas`.

Start the stack:

```bash
docker-compose up -d
docker ps   # all 5 services should show (healthy) or Up
```

**Run Polis migrations manually** — polis-server does not auto-apply schema migrations on a fresh database. After the stack is up, copy the migration files into the postgres container and run them:

```bash
docker create --name tmp-migrations -v particiapp-docker_polis-schemas:/migrations alpine
docker cp tmp-migrations:/migrations /tmp/polis-migrations
docker rm tmp-migrations
docker cp /tmp/polis-migrations particiapp-docker_postgres_1:/tmp/polis-migrations
docker exec particiapp-docker_postgres_1 \
  sh -c 'for f in $(ls /tmp/polis-migrations/0*.sql | sort); do echo "$f"; psql -U polis polis -f "$f"; done'
```

Then restart polis-server:

```bash
docker-compose restart polis-server
docker ps   # polis-server should show (healthy) within ~30 seconds
```

Health check:

```bash
curl -s -o /dev/null -w "%{http_code}" http://<private-ip>:8000/
# returns 200 when particiapi is up
```

> Note: uses `docker-compose` (v1 hyphen) as installed on Debian 12. If v2 plugin is available, use `docker compose` instead.

> **Postgres data directory permissions:** Docker runs postgres as an internal user, so `~/particiapp-data/postgresql-data/` will be owned by that user, not by you. If you ever need to delete it (e.g. to re-initialise the database), use `sudo rm -rf ~/particiapp-data/postgresql-data/`.

### Polis server: our patched image (#594)

The Polis server image from particiapp does not stamp `comments.modified` when a
statement is hidden, approved or marked meta, so Polis math never sees those changes
(#594). `v2/ops/polis-server/Dockerfile` builds the same image with that one line fixed
(upstream `f79f992be`). It starts from the image by digest, not `:latest`, and the build
fails if the line does not match.

These steps run on the Cloud VPS, not on Toolforge: Polis lives there, in two stacks
side by side. "Staging" is the stack `wiki-polis-dev` talks to (project
`wiki-polis-staging`, ports 8010/8011); "production" is the one `wiki-polis` talks to
(project `particiapp-docker`, 8000/8001). See `guide_runbook.md` → *Staging environment*.
The app itself is deployed on Toolforge as usual, after these steps.

Do staging first, check it, then production. Each stack keeps its own image line, so
changing one never moves the other. On each environment, switch the image and run the
one-time stamp (steps 1–4) **before** deploying the app with meta statements (#593):
otherwise a meta mark made in between does not reach math until step 4.

1. Check that the stack runs the image the Dockerfile starts from. This must print
   `registry.gitlab.com/particiapp/polis/server@sha256:adf9b8b4…`; if it prints anything
   else, stop: the switch would change more than one line.

   ```bash
   docker image inspect -f '{{json .RepoDigests}}' "$(docker inspect -f '{{.Image}}' wiki-polis-staging_polis-server_1)"
   ```

2. Build the image. Use the branch name until it is merged, `main` after:

   ```bash
   docker build -t wiki-polis/polis-server:fd440c3e-594 https://github.com/lgelauff/wiki-polis.git#main:v2/ops/polis-server
   ```

3. Point the stack at it and restart only the Polis server:

   ```bash
   sed -i 's#image: registry.gitlab.com/particiapp/polis/server:latest#image: wiki-polis/polis-server:fd440c3e-594#' ~/particiapp-docker-staging/docker-compose.yaml
   ```

   This must show the new image; if it still shows the old one, stop:

   ```bash
   grep -n 'polis/server\|polis-server:' ~/particiapp-docker-staging/docker-compose.yaml
   ```

   ```bash
   docker-compose -p wiki-polis-staging -f ~/particiapp-docker-staging/docker-compose.yaml up -d polis-server
   ```

4. Stamp what was moderated before the fix, once. It stamps every statement in every
   conversation that has not been deleted, closed and archived consultations included
   (the app sets a Polis conversation inactive only on delete). Math rereads their
   moderation within a minute or so, so hides and meta marks made before the fix reach
   the results, closed ones included. That is intended.

   ```bash
   docker exec wiki-polis-staging_postgres_1 psql -U polis -d polis -c "UPDATE comments c SET modified = now_as_millis() FROM conversations v WHERE v.zid = c.zid AND v.is_active"
   ```

5. Check: on a consultation with votes, hide one statement and mark another meta. Within
   a minute or so, with no new votes needed, both are out of the opinion groups.

For production, the same steps with `particiapp-docker_polis-server_1`,
`~/particiapp-docker/docker-compose.yaml`, project `particiapp-docker` and
`particiapp-docker_postgres_1`. Then record it with `ops/capture_stack_overview.sh`.

**On production, pause participation around it with [maintenance mode](#maintenance-mode),
not `toolforge webservice stop`.** The site stays up, participants see a page that says
Proto is being updated and nothing is lost, and no votes, statements or arguments arrive
while the backup is taken and Polis restarts. In order:

1. On the Toolforge bastion, as the `wiki-polis` tool: turn maintenance mode on and check
   that it took (see [Maintenance mode](#maintenance-mode) for the commands).
2. Take the backups by hand: the production Polis Postgres and ToolsDB lines under
   [Backups](#backups), run once now rather than waiting for cron.
3. Steps 1–5 above, on the production stack.
4. Deploy the app on Toolforge as usual (`deploy.sh`, with `--migrate` if the release has
   migrations). Maintenance mode stays on through it; the webservice restart at the end
   is the only moment the site itself is down, for a few seconds.
5. Check the site as a site admin (the maintenance banner shows on every page), then turn
   maintenance mode off. The next `phase-scheduler` run fires whatever came due.

To undo: put the `image:` line back to the image the patch started from,
`registry.gitlab.com/particiapp/polis/server@sha256:adf9b8b45e134ad4da3596cbdf1748cb3f9f0cbf88b6d77bef0fbee43c16c8e2`
(not `:latest`, which could move), and run step 3's `up -d` again. The stamps already made
are harmless.

### Security hardening (one-time, after stack is running)

**Tighten `.env` permissions:**
```bash
chmod 600 ~/particiapp-docker/.env
```

**Clone the wiki-polis ops scripts** — the `docker exec` helper scripts referenced below (`v2/ops/*.sh`) live in the wiki-polis repo itself, not in `particiapp-docker`. This VPS needs its own checkout:

```bash
git clone https://github.com/lgelauff/wiki-polis.git ~/wiki-polis
```

Run `cd ~/wiki-polis && git pull` after future deploys to pick up ops-script changes.

**Create a read-only Postgres role** for the Flask admin connection — do not use the `polis` superuser for external connections:

```bash
docker exec -it particiapp-docker_postgres_1 psql -U polis polis -c "CREATE ROLE wiki_polis_ro WITH LOGIN PASSWORD '<strong-password>'; GRANT CONNECT ON DATABASE polis TO wiki_polis_ro; GRANT USAGE ON SCHEMA public TO wiki_polis_ro; GRANT SELECT ON ALL TABLES IN SCHEMA public TO wiki_polis_ro; ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO wiki_polis_ro;"
```

Use this role in the `POLIS_DATABASE_URL` Toolforge envvar: `postgresql://wiki_polis_ro:<password>@<private-ip>:5432/polis`

> **Use the numeric IP, not the hostname.** Toolforge pods cannot resolve the WMCS internal hostname (`*.wikimedia.cloud`) — the DSN must use the VPS's private IP address directly (e.g. `172.16.19.44`). For staging, use the same IP with port `5442`.

### Polis system account (one-time)

The wiki-polis admin panel creates Polis conversations by calling the Polis API at port 8001. This requires a dedicated Polis user account. Create it once on the VPS:

```bash
# SSH to VPS, then:
curl -s -X POST http://localhost:8001/api/v3/auth/new \
  -H 'Content-Type: application/json' \
  -d '{
    "email": "wiki-polis-system@internal.invalid",
    "password": "<strong-random-password>",
    "hname": "wiki-polis system",
    "gatekeeperTosPrivacy": true
  }'
```

A successful response returns JSON with a `uid`. Store the email and password in your password manager — they go into the `POLIS_ADMIN_EMAIL` and `POLIS_ADMIN_PASSWORD` Toolforge env vars.

> **If Polis replies "Please use HTTPS":** the port is bound to the private IP, not loopback, so add `-H 'X-Forwarded-Proto: https'` to the curl command.

### Embedding sidecar (optional, for semantic similarity)

The semantic-similarity sidecar runs on the VPS as a separate container. The Flask app
uses it for one thing: scoring how close a rewording is to its original. It is optional and
intentionally not a Toolforge dependency: without it the app uses a simpler built-in score.
The check for similar existing statements never uses the sidecar.

```bash
cd ~/wiki-polis/v2/embedding_sidecar
docker-compose -f docker-compose.embedding.yaml up -d --build
curl -fsS http://127.0.0.1:8015/health
```

Expose it only on loopback or the private Docker/VPS network. To use it, set
`STATEMENT_SIMILARITY_URL` on Toolforge to the full address of its similarity endpoint,
for example `http://<vps-private-ip>:8015/similarity`. The compose file publishes the port on
loopback only. For Toolforge to reach it, change `127.0.0.1:8015:8015` to
`<vps-private-ip>:8015:8015` in `docker-compose.embedding.yaml`, recreate the container, and
allow the port only from Toolforge. Once the address is set, every submitted rewording is sent
to the sidecar; participants are asked to confirm one only when
`STATEMENT_DERIVATIVE_MIN_SIMILARITY` is set too (see the variables below).
The HTTP contract is documented in `embedding_sidecar/README.md`.

### Backups

WMCS does not provide offsite backups for this self-hosted Postgres. Use `rclone` with
Backblaze B2 (or another offsite rclone remote) and keep only a brief local staging
copy:

```bash
sudo apt install -y rclone
rclone config   # create remote, e.g. b2:wiki-polis-postgres-backups
mkdir -p ~/particiapp-data/postgres-backups
```

Install cron on the VPS for production and staging Polis Postgres:

```cron
15 3 * * * RCLONE_REMOTE=b2:wiki-polis-postgres-backups HEALTHCHECKS_URL=https://hc-ping.com/<uuid-prod> /home/<user>/wiki-polis/v2/ops/backups/backup_polis_postgres_b2.sh --container particiapp-docker_postgres_1 --name prod
45 3 * * * RCLONE_REMOTE=b2:wiki-polis-postgres-backups HEALTHCHECKS_URL=https://hc-ping.com/<uuid-staging> /home/<user>/wiki-polis/v2/ops/backups/backup_polis_postgres_b2.sh --container wiki-polis-staging_postgres_1 --name staging
```

On Toolforge, back up ToolsDB with the same B2 remote and a MySQL option file rather
than command-line credentials:

```cron
30 4 * * * TOOLSDB_DATABASE=<creduser>__wiki-polis RCLONE_REMOTE=b2:wiki-polis-postgres-backups HEALTHCHECKS_URL=https://hc-ping.com/<uuid-toolsdb> /data/project/wiki-polis/wiki-polis/v2/ops/backups/backup_toolsdb_b2.sh
```

`backup_toolsdb_b2.sh` reads ToolsDB credentials from a MySQL option file via
`TOOLSDB_DEFAULTS_FILE`, which defaults to `$HOME/replica.my.cnf` — the standard
Toolforge-provisioned credentials file — so it does not normally need to be set explicitly.

Record the B2 application key, rclone remote name, Healthchecks URLs, Toolforge envvar
export, and VPS `.env` location in the password manager. See `guide_runbook.md` for the
restore drill.

---

## Part 2 — Toolforge: Flask app

### Requirements

Toolforge is a managed Kubernetes platform — you do not provision a server. What you need:

- A **Wikimedia developer account**: https://developer.wikimedia.org
- A **Toolforge tool account** named `wiki-polis` (created via `toolforge tools create wiki-polis`)
- A **ToolsDB database** (MySQL/MariaDB, provisioned via `sql tools` on the bastion)
- A **registered Wikimedia OAuth consumer** for the callback URL (approved by Wikimedia; can take a few days)
- Python **3.13** webservice (available by default on Toolforge; no installation needed)

You do **not** need to install Python, uWSGI, or a web server — Toolforge provides all of that. You only manage the app code, venv, and secrets.

### One-time tool setup

SSH to `login.toolforge.org`, then:

```bash
toolforge tools create wiki-polis
become wiki-polis

# Clone repo
git clone https://github.com/lgelauff/wiki-polis.git ~/wiki-polis

# ~/www/python must be a real directory (not a symlink to the repo)
mkdir -p ~/www/python
ln -s ~/wiki-polis/v2 ~/www/python/src
```

**Toolforge jobs framework access:** the tool account also needs access to the Toolforge
jobs framework (`toolforge jobs ...`). Scheduled phase transitions rely on a `phase-scheduler`
job defined in `jobs.yaml` (repo root) — a `*/5 * * * *` cron job running
`v2/bin/phase-scheduler.sh`, which runs `flask --app app process-phase-schedules`.
`deploy.sh` registers/re-asserts this job on every deploy (`toolforge jobs load
~/wiki-polis/jobs.yaml`), so no separate one-time `toolforge jobs load` step is needed —
just make sure the tool account isn't blocked from the jobs framework.

### Install Python dependencies

Dependencies must be installed **inside the webservice shell** — a venv created on the bastion won't work with uWSGI:

```bash
toolforge webservice python3.13 shell
python3 -m venv ~/www/python/venv
source ~/www/python/venv/bin/activate
pip install -r ~/wiki-polis/v2/requirements-deploy.txt
pip install --no-deps -e ~/wiki-polis/v2
exit
```

### Add uwsgi.ini

Wikimedia OAuth tokens exceed uWSGI's default 4 KB header buffer, causing silent failures. The webservice also needs **threaded workers** to handle concurrent voters — the app is I/O-bound (each request blocks on Particiapi / Polis Postgres), so threads clear far more in-flight requests than the default single-threaded workers.

The file also sets what uWSGI writes to `uwsgi.log` for each request: the method and the path, never the query string. A link with an access code (`/c/<slug>/v?v=<code>`) carries the code in the query string, so uWSGI's default request line would store it (#663).

The canonical config lives in the repo at [`v2/ops/uwsgi.ini`](ops/uwsgi.ini) (record of truth). Toolforge reads it from `~/www/python/uwsgi.ini` — that is the required location, and `deploy.sh` does **not** copy it. So copy it by hand, on **both** tools (`wiki-polis` and `wiki-polis-dev`), once at setup and again after every change to the file:

```bash
# on the tool account (after `become wiki-polis`, and again after `become wiki-polis-dev`)
cp ~/wiki-polis/v2/ops/uwsgi.ini ~/www/python/uwsgi.ini
cd ~
if test -f ~/.wiki-polis-jobs-webservice; then
  toolforge jobs show webservice && toolforge jobs restart webservice
else
  toolforge webservice restart
fi
```

Copy the whole file. Do not write a shorter one by hand: without the `log-format` line uWSGI logs the full address of every request, access codes included.

Then check that the request log no longer holds the query string. Open `https://<tool>.toolforge.org/health?v=not-a-code` once, then run on the tool:

```bash
grep -ac 'not-a-code' ~/uwsgi.log          # must print 0
grep -a 'GET /health => ' ~/uwsgi.log | tail -1   # must print one line: the new format is in use
```

If the first command prints anything but `0`, or the second prints nothing, the tool is not using the copied file; do not hand out links with codes until that is solved.

This covers the logs Proto controls. The Toolforge front proxy also sees the full address of every request; it is run by Wikimedia Cloud Services and is outside this file. Lines written to `uwsgi.log` before the change stay as they are.

The `[uwsgi]` section header is mandatory; without it uWSGI silently ignores the file and uses its 4 KB default (and single-threaded workers). The `processes`/`threads` values are a starting point for ~1000 concurrent voters — **tune them with a load test** (`synthetic_traffic.py` is out of date and must be moved to `/api/v1` first, see `ops/staging-load-test.md`), reconciling `processes × threads` with ToolsDB `max_user_connections`, the connection pools (`POLIS_HTTP_POOL_MAXSIZE` and `POLIS_PG_POOL_MAXCONN` default 20; `TOOLSDB_POOL_SIZE`+`TOOLSDB_MAX_OVERFLOW` default 10+10 = 20 total), and the pod's memory (set `mem` and `cpu` in `~/webservice.yaml` on a jobs service). See [`v2/ops/uwsgi.ini`](ops/uwsgi.ini) for the full rationale.

Opening a connection to Polis Postgres is limited to 5 seconds (`POLIS_PG_CONNECT_TIMEOUT`, in seconds), for every Polis Postgres read. Without it an unreachable database host holds each request for the system's TCP timeout. A `connect_timeout` written in `POLIS_DATABASE_URL` itself takes precedence.

An open connection whose database stops answering without closing it (host gone, network partition) is limited separately, because neither the connect limit nor Postgres's own statement limit applies there: TCP keepalives (`keepalives_idle=30`, `keepalives_interval=10`, `keepalives_count=3`) and `tcp_user_timeout=10000` (10 seconds without an acknowledgement). Such a read gives up after about 10 seconds, or up to about a minute when the database disappears after receiving the query. Requests that wait for a connection during an outage queue behind each other, so under load a request can wait longer. Each of these settings written in `POLIS_DATABASE_URL` takes precedence.

### Set secrets

**Do not pass secret values as CLI arguments** — they are logged to shell history and visible to other bastion users. Use the interactive prompt instead (input is hidden):

```bash
toolforge envvars create SECRET_KEY
toolforge envvars create OAUTH_CLIENT_ID
toolforge envvars create OAUTH_CLIENT_SECRET
toolforge envvars create PARTICIAPI_BASE_URL
toolforge envvars create DATABASE_URL
toolforge envvars create ADMIN_USERS
toolforge envvars create POLIS_SERVER_URL
toolforge envvars create POLIS_ADMIN_EMAIL
toolforge envvars create POLIS_ADMIN_PASSWORD
toolforge envvars create POLIS_DATABASE_URL
toolforge envvars create RATELIMIT_KEY_PREFIX
toolforge envvars create RATELIMIT_IDENTITY_SECRET
toolforge envvars create PARTICIAPI_SUB_SECRET
```

> **`PARTICIAPI_SUB_SECRET` is a long-lived master credential.** It lets the proxy
> assert any logged-in user's identity to Particiapi (cross-device stable participant).
> It must match Particiapi's config key `TRUSTED_SUB_SECRET` — which is set from the
> environment variable **`PARTICIAPI_TRUSTED_SUB_SECRET`**, since the image loads config
> via `from_prefixed_env("PARTICIAPI")` and strips the prefix. Setting the bare name does
> nothing, silently. It is sent to `PARTICIAPI_BASE_URL`
> on every identity bind — so that link **must be encrypted (WireGuard/TLS) or loopback**.
> A wire-capture of this secret, combined with the enumerable xid, would let an attacker
> forge any user's identity — so do not set it until the Toolforge↔VPS hop is encrypted
> (WireGuard/TLS) or loopback. If the secret is sent over a cleartext non-loopback
> transport the app logs a warning on every bind. Leave `PARTICIAPI_SUB_SECRET` unset to
> fall back to the old anonymous-per-session behaviour.

Non-secret values can be passed as arguments:

```bash
toolforge envvars create OAUTH_REDIRECT_URI 'https://wiki-polis.toolforge.org/oauth-callback'
toolforge envvars create TRUSTED_HOSTS 'wiki-polis.toolforge.org'
toolforge envvars create ACCOUNT_ELIGIBILITY_URL 'https://canivote.toolforge.org'
```

Values to enter at the prompts:
- `SECRET_KEY` — your strong random secret
- `OAUTH_CLIENT_ID` / `OAUTH_CLIENT_SECRET` — from OAuth registration
- `PARTICIAPI_BASE_URL` — `http://<vps-private-ip>:8000`
- `DATABASE_URL` — `mysql+pymysql://<creduser>:<password>@tools.db.svc.wikimedia.cloud/<creduser>__wiki-polis?charset=utf8mb4` (see ToolsDB step below for `<creduser>`)
- `ADMIN_USERS` — your Wikimedia username, exact capitalisation (e.g. `YourUsername`)
- `POLIS_SERVER_URL` — `http://<vps-private-ip>:8001` (Polis server, for conversation creation)
- `POLIS_ADMIN_EMAIL` — email of the Polis system account (see Polis system account step below)
- `POLIS_ADMIN_PASSWORD` — password of the Polis system account
- `POLIS_DATABASE_URL` — `postgresql://wiki_polis_ro:<password>@<vps-private-ip>:5432/polis` — use the password set when creating the `wiki_polis_ro` role (see Security hardening step above); do not use the `polis` superuser here
- `RATELIMIT_KEY_PREFIX` — unique Redis key namespace for this deployment; generate a random value such as `wiki-polis:prod:<random>:` for production and a different one for staging
- `RATELIMIT_IDENTITY_SECRET` — strong random HMAC key used to hash client identities before Flask-Limiter writes Redis keys
- `TRUSTED_HOSTS` — comma-separated allowed request hostnames, for example `wiki-polis.toolforge.org`; add explicit staging hostnames on staging deployments
- `ACCOUNT_ELIGIBILITY_URL` — canivote **base URL** (for example `https://canivote.toolforge.org`) for the optional join-time eligibility gate. This is a base, not an endpoint: the app calls `<base>/check?user=&policy=`. Leave it blank (the default) to keep the gate offline; set it only where conversations carry a canivote **policy id** as their eligibility id, not a legacy event id.

Toolforge exposes shared Redis through the global `TOOL_REDIS_URI` environment variable, so production does not normally need a `RATELIMIT_STORAGE_URI` envvar. If running the Flask frontend directly on a Wikimedia VPS or overriding Toolforge Redis, set `RATELIMIT_STORAGE_URI` to a Redis URL such as `redis://<vps-private-ip>:6379/0`; production startup rejects local limiter backends such as `memory://`. On Toolforge, rate limits are keyed on the signed-in account or the browser session, never on forwarded headers: the staging measurement in #411 showed that Toolforge passes no address that tells visitors apart. On a Wikimedia VPS, set `TRUST_PROXY_HEADERS=1` only when the Flask app is behind a reverse proxy that overwrites incoming forwarding headers.

> `toolforge envvars list` shows names only, not values. Keep a local record.

> `toolforge envvars` has no `update` command — to change a value, delete and recreate: `toolforge envvars delete <NAME>` then `toolforge envvars create <NAME>`.

The app reads secrets from env vars via `_read_secret()` in `app.py`. On Kubernetes it also checks `/run/secrets/wiki-polis/<name>` first, so either mechanism works.

### Create ToolsDB database

```bash
sql tools   # opens MySQL as your tool user
SELECT SUBSTRING_INDEX(CURRENT_USER(), '@', 1);   -- note this value, it's your <creduser>
CREATE DATABASE `<creduser>__wiki-polis` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
exit
```

The database name must use the exact credential username shown by `CURRENT_USER()` — you cannot choose it freely. It will be a numeric ID like `s11111` (not a tool name). Use this same value in the `DATABASE_URL` envvar above.

### Register Wikimedia OAuth application

Go to https://meta.wikimedia.org/wiki/Special:OAuthConsumerRegistration and register a consumer:

- **Callback URL:** `https://wiki-polis.toolforge.org/oauth-callback`
- **Grants:** Basic rights, confirm email address

Fill in `OAUTH_CLIENT_ID`, `OAUTH_CLIENT_SECRET`, and `OAUTH_REDIRECT_URI` envvars above once approved.

### Initialise database and start

```bash
# init-db must run inside the webservice shell — envvars are not available on the bastion
toolforge webservice python3.13 shell
source ~/www/python/venv/bin/activate
cd ~/wiki-polis/v2
flask --app app.py init-db
exit

# start from the bastion
cd ~   # webservice commands must run from home directory
# Legacy provisioning only. For a prepared jobs service use
# toolforge jobs load ~/webservice.yaml instead (see the cutover guide).
toolforge webservice python3.13 start
```

### Verify

```
https://wiki-polis.toolforge.org/          → home page (login prompt)
https://wiki-polis.toolforge.org/login     → redirects to Wikimedia OAuth
```

---

## Recording what is running

The stack has no single version number. Polis arrives as container images tagged
`:latest`, built by a third party from a pinned upstream commit; Particiapi may be a
locally built image; the app is a git checkout. Nothing in that records which combination
was live on a given day — which is exactly what you need when results look wrong months
later and you are trying to work out what changed.

So capture it. Occasionally, and after any deploy that changes the backend:

```bash
bash ~/wiki-polis/v2/ops/capture_stack_overview.sh production
```

Run it on **each host** that holds part of an environment — the Cloud VPS sees the
container images, Toolforge sees the app — and use `staging` or `local` as appropriate.
It rewrites `v2/ops/stack-overview-<env>.md` and appends one line to
`v2/ops/stack-history.jsonl`. **Commit both.** They are deliberately public: digests,
commit SHAs and dates, no secrets, no hostnames, no paths.

Environments drift apart, and staging and production will usually sit one or more cycles
behind local. That is expected. The value is that the gap becomes visible instead of
guessed.

> It is not run automatically from `deploy.sh` on purpose: `deploy.sh` operates inside a
> checkout it also pulls into, and writing tracked files there would collide with the next
> deploy.

## Maintenance mode

One switch pauses participation without stopping the site (#619): a flag file in the
tool's home. The app checks it on every request, so turning it on or off needs no deploy
and no restart.

While it is on:

- **Every write is refused, for everyone, site admins included**: votes, statements,
  arguments, flags, joining, identity reveal and every admin command answer `503` with
  error code `maintenance` and `Retry-After: 300`. The SPA shows "Proto is being updated"
  in place of its own error. No participation data changes, so a backup taken now has
  every vote, statement and argument there is. Some rows still change: login sessions
  are stored in the database, logging in creates or updates the participant's row, and a
  site admin who opens a voucher link still redeems it.
- **Participants** who open a consultation (`/c/<slug>`, the voucher page, an invitation
  link, the reveal page) get the branded 503 page: Proto is being updated, nothing they
  entered is lost, try again in a few minutes.
- **Organizers and moderators** get the same notice on the console screens that need Polis
  (statements, featured statements, report preview, ending a consultation).
- **Reading stays possible** where it needs no Polis call: the front page, the
  consultation lists, about pages, the moderation log, the published report and
  outputs, the help pages. Logging in and out still works.
- **Site admins** can still open every page, and see a banner that maintenance mode is
  on, so it is not left on by mistake.
- **The `phase-scheduler` job, `process-reminders` and `check-talk-posts`** skip their run and log
  `Skipping: maintenance mode is on (<path of the flag file>).` The first run after the
  switch is off handles whatever came due.
- **Open pages come back by themselves**: a screen showing the maintenance notice asks
  again every 30 seconds, and so does a site admin's banner.

Not covered: the few seconds of the webservice restart at the end of a deploy.

The commands run on the Toolforge bastion, from any folder.

### Production (`wiki-polis`)

Become the tool:

```bash
become wiki-polis
```

Turn it on:

```bash
touch /data/project/wiki-polis/maintenance.flag
```

Check that the app sees it. It must print `True`. A webservice that is down answers
`503` too, so this asks the app itself rather than looking at a status code:

```bash
curl -s https://wiki-polis.toolforge.org/api/v1/session | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["maintenance"])'
```

Turn it off:

```bash
rm -f /data/project/wiki-polis/maintenance.flag
```

Check that it is off. It must print `False`:

```bash
curl -s https://wiki-polis.toolforge.org/api/v1/session | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["maintenance"])'
```

### Staging (`wiki-polis-dev`)

Become the tool:

```bash
become wiki-polis-dev
```

Turn it on:

```bash
touch /data/project/wiki-polis-dev/maintenance.flag
```

Check that the app sees it. It must print `True`:

```bash
curl -s https://wiki-polis-dev.toolforge.org/api/v1/session | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["maintenance"])'
```

Turn it off:

```bash
rm -f /data/project/wiki-polis-dev/maintenance.flag
```

Check that it is off. It must print `False`:

```bash
curl -s https://wiki-polis-dev.toolforge.org/api/v1/session | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["maintenance"])'
```

### Where the file lives

The app reads `maintenance.flag` in the tool's home (`$TOOL_DATA_DIR`, or the home
directory where that is not set). The webservice, the scheduled jobs and the bastion must
all see the same file: the session check above shows the webservice does, and a job's
`Skipping:` line names the file it read. A flag file that cannot be read (a permission
error, say) counts as off, and the app logs a warning. The `MAINTENANCE_FLAG_PATH` envvar
moves the file, which is not normally needed.

## Ongoing deploys

> Allow several minutes. The script prints timings for each step. A Node 22 job
> runs the build, skipping the install when its inputs match the recorded stamp.
> Python dependencies, any requested migration, scheduled jobs and the restart
> are measured separately. See [staging measurements](ops/webservice-jobs.md#timing-a-staging-deploy)
> for the owner-only rehearsal, including the first anonymous browser load.
>
> Wait it out rather than interrupting — a deploy killed midway can leave dependencies
> synced against a revision whose assets were never built. The `--expect` guard only
> protects the start of the run, not the middle.

```bash
# On Toolforge bastion, guard the account before any manual deployment commands:
source ~/wiki-polis/v2/ops/toolforge-account-guard.sh || exit 1
wiki_polis_require_tool_account 'manual wiki-polis deployment' || exit 1
cd ~/wiki-polis && git pull
pip install -r ~/wiki-polis/v2/requirements-deploy.txt
pip install --no-deps -e ~/wiki-polis/v2
```

If the deploy includes database migrations, run them **before** restarting (see [Database migrations](#database-migrations) below).

```bash
# Keep this in the same guarded shell, or source/check again if starting a new one.
source ~/wiki-polis/v2/ops/toolforge-account-guard.sh || exit 1
wiki_polis_require_tool_account 'manual webservice restart' || exit 1
cd ~   # webservice commands must run from home directory
if test -f ~/.wiki-polis-jobs-webservice; then
  toolforge jobs show webservice && toolforge jobs restart webservice
else
  toolforge webservice restart
fi
```

Or use the deploy script (which handles all steps):

```bash
bash ~/wiki-polis/deploy.sh
```

Before fetching or changing the checkout, `deploy.sh` checks `whoami` and allows only
`tools.wiki-polis`, `tools.wiki-polis-dev` and `tools.proto` (the tool the app moves to,
#440). Any other account aborts with its name and
a warning about the active `become` context. For a deliberately new Toolforge account,
set the one-command override `ALLOW_UNKNOWN_TOOL=1`; it prints a prominent warning and
leaves the revision-pinning checks intact. Do not export this override globally.

```bash
ALLOW_UNKNOWN_TOOL=1 bash ~/wiki-polis/deploy.sh <branch> --expect <sha>
```

The same account guard is sourceable for manual operations; use it immediately before
the first command that changes Toolforge state (examples above).

Deploy a named branch only while it remains a live `origin` ref, and pin the
reviewed commit when staging a moving development branch:

```bash
bash ~/wiki-polis/deploy.sh refactor/spa-api-foundation --expect 94fda38
```

For a pull request whose head branch belongs to a fork, deploy GitHub's pull ref
directly instead of temporarily changing `origin`:

```bash
bash ~/wiki-polis/deploy.sh --pr 303 --expect 94fda38
```

To go back to an earlier commit, pass its SHA (7 to 40 characters). A branch on GitHub must
contain it:

```bash
bash ~/wiki-polis/deploy.sh 94fda38
```

This works for commits whose own `deploy.sh` knows it, because the script restarts itself from
the checked-out revision. For an older commit the script stops before it changes anything:
create a branch at that commit on GitHub and deploy the branch.

The script fetches with pruning and validates `--expect` before installing
dependencies, building assets, running migrations, or restarting the service. A
deleted branch, missing pull ref, or SHA mismatch therefore fails closed.
Python dependencies are installed from `v2/requirements-deploy.txt`, an exact
production snapshot exported from `v2/uv.lock`; the editable app install then uses
`--no-deps` so pip cannot silently re-resolve a different graph on Toolforge.

### Skipped installs

`deploy.sh` skips installs whose inputs have not changed since the last successful
install (#536 part a). The helpers are in `v2/ops/deps-stamp.sh`; a stamp file holds a
sha256 of the inputs and is written only after the install succeeds.

| Install | Skipped when unchanged | Stamp file |
|---|---|---|
| Both `pip install` commands | `v2/requirements-deploy.txt`, `v2/pyproject.toml`, the venv's `python -VV` and the packages installed in the venv (the names of its `*.dist-info` entries, which carry the versions) | `~/www/python/venv/.wiki-polis-deps.sha256` |
| `npm ci` (in `v2/bin/build-spa.sh`) | `v2/frontend/package.json`, `v2/frontend/package-lock.json` and `node --version` | `~/wiki-polis/v2/frontend/node_modules/.wiki-polis-lock.sha256` |

`npm run build` runs on every deploy. A skipped install prints "requirements unchanged;
skipping pip install" or "package.json and package-lock.json unchanged; skipping npm ci".
If hashing fails (no `sha256sum`, an unreadable file), the deploy does a full install, as
before. A new venv or a deleted `node_modules` has no stamp, so it also gets a full install.
A failed install removes the stamp first, so the next deploy installs again.

Because the pip stamp includes what is installed, a venv changed by anything other than this
`deploy.sh` gets a full install on the next deploy: an older revision's `deploy.sh` (deploying
a revision from before #536, for a rollback or with `--pr`, re-runs that revision's script,
which installs its own requirements and leaves the stamp alone), or the manual `pip install`
steps above when they change what is installed. The npm stamp has no such check: it lives in
`node_modules`, which `npm ci` replaces, and `build-spa.sh` removes it before running `npm ci`.

To force a full install anyway, for instance after editing files inside the venv or
`node_modules` by hand, delete the stamp before deploying:

```bash
rm -f ~/www/python/venv/.wiki-polis-deps.sha256                          # pip
rm -f ~/wiki-polis/v2/frontend/node_modules/.wiki-polis-lock.sha256      # npm ci
```

The manual steps above always run both `pip install` commands and do not touch the stamps.

Run one deploy at a time. `deploy.sh` takes a lock on `~/.wiki-polis-deploy.lock` before it
fetches, and a second `deploy.sh` started while the first is still running stops at once with
"another deploy.sh is running" and changes nothing. The lock only covers `deploy.sh`: do not run
the manual steps above while a deploy is in progress.

`deploy.sh` also runs `toolforge jobs load ~/wiki-polis/jobs.yaml` on every deploy, re-asserting
the `phase-scheduler` scheduled job (see [One-time tool setup](#one-time-tool-setup) above). This
step is non-fatal but loud — if `toolforge jobs load` fails, the script prints an error and
continues the web deploy, but scheduled phase transitions won't fire until the job is reloaded
manually.

The job keeps running during a deploy. Between the checkout and `flask db upgrade` the code
expects a newer schema than the database has, so `process-phase-schedules` compares the
database's Alembic revision with the code's head first: if the database is behind the code, it
prints "Skipping: migrations pending" and exits 0 without touching any conversation. The first
run after the migration fires whatever came due in the meantime. A database the code does not
know (ahead of it, after a rollback) runs as before. A skipped run sends no failure email, so if
a revision with a new migration was deployed without `--migrate`, or its migration failed,
scheduled transitions stay silently paused until the database is at head: run
`deploy.sh --migrate` again.

Without `--migrate`, `deploy.sh` first asks the database which migration it is at, in a
one-off job (`v2/ops/check_migrations.py`). If the revision has migrations that have not run,
it stops before the build and the restart: make a dump and run it again with `--migrate`. A
database ahead of the code (a rollback of only the code) passes.

### Frontend build and serving jobs

Both existing services and [webservice jobs](ops/webservice-jobs.md) run
`v2/bin/build-spa.sh` as a one-off `node22` job with 2 GiB and shared home.
Check `toolforge jobs images` and quota on staging before using this path.
The build runs TypeScript and Vite, so it needs the locked development dependencies.
The job writes to `v2/frontend/dist/spa-next`, not to the live files. After the build, the
migration and the scheduled jobs, `deploy.sh` moves that folder to `v2/static/spa` and restarts
at once. A failed job or missing completion file stops the deploy before that, so visitors keep
the old frontend. The replaced build is kept in `v2/frontend/dist/spa-previous`, and its files
are copied along once for pages that are still open. If the restart command fails, the script
puts the previous build back.

The owner controls the webservice cutover on each tool. Only the serving process
changes then. The script keeps the legacy restart command until the marker
is present because a jobs restart silently succeeds when the job does not exist.
After cutover use `toolforge jobs show webservice` and `toolforge jobs logs webservice`
to check status and logs. Interactive setup still uses the legacy debug shell.

### Node 22 build image

WMCS added the `node22` image on 2026-11-04
([T443499](https://phabricator.wikimedia.org/T443499)) and decides which 22.x it has. The Node
security release of 2026-10-20 fixed 22.23.4. To see the version, open the shell with
`toolforge webservice --backend=kubernetes node22 shell`, run `node --version` in it, then `exit`.
The job is build-only: it starts no server process and handles no user input. CI builds and tests
with the exact patched Node 24.22.1.

The build needs Node 22.12.0 or later (vite's `engines` range). The strictest 22.x range in the lock
file is 22.22.2 (jsdom, tests only); on an older 22.x, `npm ci` warns about it but does not stop.

### Buildservice status

Toolforge buildservice has been evaluated but is **not** the default deploy path. The
live app is under `v2/`, not at the repository root, so a build must be given that folder
explicitly. Use the
current `python3.13` webservice flow until a staging pilot with an explicit `v2/`
Dockerfile/build context passes. See `ops/toolforge-buildservice.md`.

---

## Database migrations

Use `bash ~/wiki-polis/deploy.sh --migrate` on the bastion. The one-off
Python job receives Toolforge envvars directly, including `DATABASE_URL`.
Use the manual debug shell below only for diagnosis or a supervised fallback.

### `deploy.sh --migrate` and `MIGRATION_MODE`

The one-off job runs `MIGRATION_MODE=1 flask --app app db upgrade` using
the shared Python 3.13 venv. This skips web-only checks for trusted hosts and
rate limiting in the migration process. Never set migration mode for the serving
app. No per-secret calls, value parsing, or exports on the bastion are needed.

### Migration history

Ordered chain (oldest → newest); the current head is `dfc92a465b81`. Run `flask --app app db upgrade` to apply everything up to the head — you do not apply these individually.

The chain is linear except for one fork (rows 28 onwards are linear again): rows 25 and 26 both descend from row 24 (`a8b9c0d1e2f3`) and were developed in parallel, and row 27 is a merge revision (empty `upgrade()`/`downgrade()`) whose `down_revision` is the tuple of both. Alembic applies 25 and 26 in either order; `db upgrade` handles this automatically. Issue numbers come from each migration's docstring; where the docstring has none, the PR that merged it is given instead.

| Order | Revision | Description |
|---|---|---|
| 1 | `65de8d5c7314` | Adds `closed_at`, `public_username`, `revealed_at`. |
| 2 | `b959def66404` | Adds `conversations.paused`. |
| 3 | `99f8b42af697` | Adds `arguments.hidden`. |
| 4 | `a3f1c8e2d905` | Adds `participations.new_stmt_ids`. |
| 5 | `3e86727dbcee` | Phase 6 — adds `phase_informed_voting`, `phase6_polis_conversation_id` to conversations; `phase6_polis_statement_id` to featured_statements; UNIQUE constraints and index. |
| 6 | `f667548e9519` | Adds `participations.phase6_card_order` (JSON, nullable). |
| 7 | `c1a2b3d4e5f6` | Adds `conversations.phase_cleanup` (boolean, default off) — the passive phase between argument mapping and informed voting (#163). |
| 8 | `d2e3f4a5b6c7` | Adds the append-only `audit_events` table (#135). |
| 9 | `e3f4a5b6c7d8` | Adds `statement_provenance` and `statement_similarity_scores` tables for derivative-statement tracking (#143). |
| 10 | `4b6c7d8e9f01` | Adds `participants.xid_key_version` (legacy plain-sha256 vs. HMAC-keyed xid) (#96). |
| 11 | `5c7d8e9f0123` | Adds `arguments.proposer_pseudonym`, backfills it, and drops `arguments.proposer_id` (#113). |
| 12 | `6d8e9f012345` | Adds conversation/participation eligibility-gate columns (`eligibility_event_id`, `eligibility_label`, `eligibility_status`, `eligibility_checked_at`, `eligibility_detail`) (#146). The three `participations.eligibility_*` columns are deprecated since `e2f3a4b5c6d7` (#406): kept, no longer read or written. |
| 13 | `7e9f01234567` | Adds `participants.is_demo` marker (#223). |
| 14 | `a4b5c6d7e8f9` | Adds `conversations.recommended_quantities` (JSON) (#160). |
| 15 | `b5c6d7e8f9a0` | Adds `conversations.phase_route` (default `default_7`) (#173). |
| 16 | `c6d7e8f9a0b1` | Adds scheduled phase-transition fields to `conversations` (`scheduled_transition_at`, `scheduled_transition_target`, `scheduled_transition_frozen`) (#164). |
| 17 | `d7e8f9a0b1c2` | Adds `conversations.report_filter_snapshot` (JSON) (#186). |
| 18 | `a4b5c6d7e8fa` | Widens the `admin_roles.role` enum to add the organizer role (#154). |
| 19 | `b4c5d6e7f8a9` | Adds `participations.last_engagement` (#42). |
| 20 | `c4d5e6f7a8b9` | Adds the `conversation_bans` table (#60). |
| 21 | `d5e6f7a8b9c0` | Adds the `content_flags` table (statement/argument moderation flags) (#138). |
| 22 | `e6f7a8b9c0d1` | Adds the `command_receipts` table (durable, idempotent browser command receipts) (PR #303). |
| 23 | `f7a8b9c0d1e2` | Adds the `statement_pass_signals` table (optional `unsure`/`confusing` pass reasons) (PR #303). |
| 24 | `a8b9c0d1e2f3` | Adds `conversations.statement_moderation_policy` (`moderate`/`auto_approve`, nullable) (PR #303). **Fork point** — rows 25 and 26 both revise this. |
| 25 | `b0c1d2e3f4a5` | ↳ *Branch A.* Adds gated-process access settings to `conversations` (`gated`, `gating_type`, `announce`, `information`, `results_shared`, `show_usernames`, `access_request_text`) and `conversation_invites` (`mw_user_id`, `invited_by`); migrates legacy admission and backfills invites (PR #427). |
| 26 | `6a7090c4c5d7` | ↳ *Branch B.* Adds `participants.account_kind` (default `wikimedia`) and `participants.conversation_id`; makes `mw_user_id`/`mw_username` nullable for voucher identities (PR #426). |
| 27 | `c1d2e3f4a5b6` | **Merge revision** of `b0c1d2e3f4a5` + `6a7090c4c5d7` — no schema change (PR #439). |
| 28 | `d3e4f5a6b7c8` | Adds the `voucher_batches` and `voucher_codes` tables (codes stored only as an HMAC; at most one code per participant) (PR #442). |
| 29 | `e1f2a3b4c5d6` | Stores the fixed access answers of practice (demo) consultations on every demo conversation. |
| 30 | `a7b8c9d0e1f2` | Adds the `reminders` and `reminder_deliveries` tables, and `conversations.reminder_wiki` and `reminder_talk_names_consultation` (#577). |
| 31 | `b8c9d0e1f2a3` | Rewrites five stored plain-text columns (arguments, ban summaries, flag notes) clean instead of HTML-escaped, and widens `arguments.body` from 280 to 1000 (#616). Dump the affected rows first (query in the migration). |
| 32 | `c9d0e1f2a3b4` | Adds `voucher_batches.link_resume_until` (#412). |
| 33 | `d0e1f2a3b4c5` | Adds `participations.consent_at` and `consent_version` (#517). |
| 34 | `e2f3a4b5c6d7` | Adds the `eligibility_verdicts` table, one verdict per account and policy (#406 part a). |
| 35 | `f3a4b5c6d7e8` | Adds the `reminder_optins` table (reminder choices per channel and message type) (#576 part b). |
| 36 | `a5b6c7d8e9f1` | Adds the `reminder_mail_states` table (accounts wiki-mail cannot reach: one talk-page note, then a pause) and the delivery status `delayed_not_emailable`; widens `reminder_deliveries.status` to 32 (#579). |
| 37 | `b6c7d8e9f0a1` | Adds `reminders.staff_run`: a staff run counts as a reminder of its own (#576). |
| 38 | `c7d8e9f0a1b2` | Adds `conversations.reminder_channels`, chosen by the organizer. |
| 39 | `d8e9f0a1b2c3` | Adds `conversations.new_statements_closed` (#304 part a). |
| 40 | `ec8d7db6715c` | Adds `conversations.short_title` (#688). |
| 41 | `e9f0a1b2c3d4` | Adds the `statement_revisions` table (corrections of featured statements) (#600). |
| 42 | `9461d309d17e` | Rewrites stored introduction and closing texts from HTML to Markdown (#631 part a). **On a database below this row, check first:** `flask --app app db upgrade e9f0a1b2c3d4`, then `flask --app app markdown-check` (read-only); fix the texts it lists, then upgrade to the head. |
| 43 | `4a0816c3d9e2` | Adds the `copied_statements` table (where a duplicated consultation's statements came from) (#408). |
| 44 | `b759c0de0001` | Adds the `published_reports` table (the report as stored at publication) (#759). |
| 45 | `ab304e3a79cd` | Adds `conversations.scheduled_close_statements` (close new statements 24 hours before a scheduled end of Explore) (#304). |
| 46 | `ab287f1a900d` | Adds the category `unclear` to `content_flags.category` (#287). |
| 47 | `ab677fe19a0d` | Adds the `feature_preferences` table (optional interface settings per account) (#677). |
| 48 | `89f1bace2d47` | Adds the `consultation_labels`, `conversation_labels` and `consultation_counts` tables (#499, #500). |
| 49 | `c2714e8fb3a0` | Adds the `dashboard_preferences` table, and `conversations.code_entries_accepted` and `code_entries_invalid` (#664). |
| 50 | `71bca1ea23d4` | Adds the `consultation_requests` table (requests to organize a consultation) (#291). |
| 51 | `d87e5a4509ba` | Adds `consultation_counts.generation` and makes the counts and `taken_at` nullable, so an attempt without counts can be kept (#500). |
| 52 | `2a67bade013c` | Adds the `reminder_wiki_approvals` and `reminder_mail_slots` tables (#725, #589). |
| 53 | `47f2e65ab09c` | Adds the `recognition_links` table (#486). |
| 54 | `b84afc5812ad` | Adds the `published_report_pdfs` table (one public PDF per report version) (#766). |
| 55 | `dfc92a465b81` | Adds `published_reports.pdf_last_attempt_at` (#766). |
| 56 | `c1d766ab40e2` | Adds `published_reports.withdrawn_at` (earlier report versions a site admin withdrew) (#766). Undoing it makes those versions public again. **Current head.** |

Verify the live head with `flask --app app db current` and confirm it matches the last row of the table after deploying. When new migrations land, append them here. `flask --app app db heads` must print exactly one revision; if it prints two, parallel branches have each added a migration and a merge revision (`flask --app app db merge -m "..." <head1> <head2>`) is needed before deploying.

> **If `db upgrade`/`db stamp` ever fails with `Can't locate revision identified by '...'`:** the live `alembic_version` table is stamped at a revision that no longer exists in this chain — almost certainly a squashed/renamed migration from a branch that was reconciled differently than what actually got deployed (this happened once, 2026-07-10, after a long-overdue big-bang deploy). Diagnose with `flask --app app db history` and compare against the table above to find where the live stamp actually sits in the *real* chain, then re-point it with `flask --app app db stamp --purge <correct-revision>` (`--purge` is required — a plain `stamp` still tries to resolve the invalid current value and fails the same way) before running `db upgrade` again. Back up any table a skipped/renamed migration touches first.

### Check whether a migration is needed

After `git pull`, check if the new commits added any migration files:

```bash
ls ~/wiki-polis/v2/migrations/versions/
```

If there are new files since the last deploy, run the migration steps below before restarting.

### Run migrations manually in the legacy debug shell

```bash
# On the Toolforge bastion, verify the active account before opening the migration shell.
source ~/wiki-polis/v2/ops/toolforge-account-guard.sh || exit 1
wiki_polis_require_tool_account 'manual database migration' || exit 1

# Step 1 — enter the webservice shell (envvars are available here)
toolforge webservice python3.13 shell

# Step 2 — activate the venv (flask is not on PATH by default)
source ~/www/python/venv/bin/activate

# Step 3 — run the migration from the app directory
cd ~/wiki-polis/v2
flask --app app db upgrade

# Step 4 — exit the webservice shell
exit
```

Expected output:

```
INFO  [alembic.runtime.migration] Context impl MySQLImpl.
INFO  [alembic.runtime.migration] Will assume non-transactional DDL.
INFO  [alembic.runtime.migration] Running upgrade <prev> -> <new>, <description>
```

No output after "Will assume non-transactional DDL." means the database is already up to date.

### After migration — restart the webservice

Run this from the **bastion** (not inside the webservice shell):

```bash
source ~/wiki-polis/v2/ops/toolforge-account-guard.sh || exit 1
wiki_polis_require_tool_account 'manual post-migration restart' || exit 1
cd ~
if test -f ~/.wiki-polis-jobs-webservice; then
  toolforge jobs show webservice && toolforge jobs restart webservice
else
  toolforge webservice restart
fi
```

### Verify

Check the live app returns 200, then inspect the log for errors:

```bash
tail -50 /data/project/wiki-polis/uwsgi.log | grep -v lseek
```

### If something goes wrong — rollback

**A downgrade can delete data.** For example, undoing `b84afc5812ad` drops all stored
report PDFs, and undoing `b759c0de0001` drops all stored reports and their earlier versions. Read the migration's docstring first and dump the
tables it touches. Often rolling back only the code is enough; the docstring says when the
downgrade is needed too.

**Rolling back only the code to a revision without `ab287f1a900d`** ("unclear" as a reason to flag
a statement, #287): the older code cannot read such a flag, and the moderation flags of that
consultation do not open. Leave the schema as it is. Right after the older code is live (until
then new "unclear" flags can still come in), move these flags to "other"; the reason stays in the
note. On the bastion, with the Toolforge envvars loaded and the venv active, in `v2/`:

```bash
MIGRATION_MODE=1 flask --app app shell <<'PY'
from db import db
from sqlalchemy import text
moved = db.session.execute(text(
    "UPDATE content_flags SET detail = CONCAT('Unclear wording', COALESCE(CONCAT(': ', detail), '')), "
    "category = 'other' WHERE category = 'unclear'"))
db.session.commit()
print('flags moved:', moved.rowcount)
PY
```

Going forward again later needs nothing extra; these flags stay under "other".

To undo the last migration:

```bash
# On the Toolforge bastion, verify the active account before opening the rollback shell.
source ~/wiki-polis/v2/ops/toolforge-account-guard.sh || exit 1
wiki_polis_require_tool_account 'manual database rollback' || exit 1

toolforge webservice python3.13 shell
source ~/www/python/venv/bin/activate
cd ~/wiki-polis/v2
flask --app app db downgrade   # rolls back one step
exit
```

Then revert the code change and follow the guarded restart steps above.

Rolling back the code with `deploy.sh` (an older branch, [commit](#ongoing-deploys) or `--pr`) needs nothing extra for
the install stamps (see [Skipped installs](#skipped-installs)). If the older revision has other
lock files, its dependencies are installed as on any deploy. If it predates #536, its own
`deploy.sh` runs and installs its requirements without updating the stamp; the next deploy of a
newer revision sees the changed venv and installs again. A manual `pip install` that changes
what is installed likewise forces a full install on the next deploy.

### Toolforge gotchas specific to migrations

| Symptom | Cause | Fix |
|---|---|---|
| `RuntimeError: DATABASE_URL is not set` | Running `flask` on the bastion shell without exporting envvars | Use `deploy.sh --migrate`, or export manually (see below) |
| `flask: command not found` | Venv not activated | `source ~/www/python/venv/bin/activate` |
| `Error: No such command 'db'` | Wrong working directory or FLASK_APP not set | `cd ~/wiki-polis/v2` first, then `flask --app app db upgrade` |
| `No such file or directory: .../activate` | Wrong venv path | Run `find /data/project/wiki-polis -name activate -path "*/venv/*"` to find the real path |

### Exporting envvars manually

`toolforge envvars show <NAME>` outputs a two-column table, not a raw value:

```
name        value
SECRET_KEY  <value>
```

To export an envvar to the shell:

```bash
export SECRET_KEY=$(toolforge envvars show SECRET_KEY | tail -1 | awk '{print $NF}')
```

**This only works on the bastion.** `toolforge` is not installed inside `toolforge webservice python3.13 shell` (confirmed 2026-08 — `bash: toolforge: command not found`), and `/run/secrets/wiki-polis/<name>` is also **not** mounted in that debug shell (despite being what `_read_secret()` in `app.py` reads from at runtime — that mount exists in the actual serving pod, not this ad-hoc shell). So the pattern above cannot be run from inside the webservice shell itself.

If you need a secret value inside the webservice shell (e.g. to run a one-off script that isn't wired into `flask --app app.py ...`), fetch it on the bastion first, then pass it in without echoing it to the screen or shell history:

```bash
# On the bastion:
toolforge envvars show DATABASE_URL   # note the value

# Inside the webservice shell:
read -rs DATABASE_URL   # paste the value at the hidden prompt, press Enter
export DATABASE_URL
```

`deploy.sh --migrate` does this automatically — it loads **all** Toolforge envvars dynamically (the full `toolforge envvars list`), so every required variable is present with no hard-coded list to maintain. `flask --app app db upgrade`, run via `deploy.sh --migrate`, is the supported path precisely because it avoids this gap.

---

## Toolforge gotchas

| Issue | Fix |
|---|---|
| `pip install` breaks uWSGI | Always install inside `toolforge webservice python3.13 shell` |
| OAuth callback fails silently | `uwsgi.ini` must have `[uwsgi]` section header + `buffer-size = 65536`; without the header uWSGI ignores the file |
| `webservice restart` fails | Must run from `~`, not from inside the repo |
| Frontend build dies with "JavaScript heap out of memory" in the Node shell pod | The default pod is too small for the SPA build; `deploy.sh` asks for `--mem 2Gi`. If a deploy stopped there, the site still runs the old version: run `deploy.sh` again |
| A change to `deploy.sh` itself had no effect on the deploy that brought it | bash keeps reading the copy of the script it started with. `deploy.sh` now notices when the checkout changed it and restarts itself once (`DEPLOY_REEXEC=1`), pinned to the same revision with `--expect` |
| `error: Your local changes to the following files would be overwritten by checkout: v2/frontend/src/api/schema.ts` | The frontend build regenerates that tracked file in place (`api:generate`). `deploy.sh` now restores it before switching revisions. Any other file named in that message is a local edit: commit, stash or discard it by hand, then deploy again |
| No SQLite CLI on Toolforge | Use `python3 -c 'import sqlite3; ...'` if needed |
| Replica DBs unavailable locally | `get_polis_stats()` already handles missing `POLIS_DATABASE_URL` gracefully |
| "lseek: Illegal seek" in logs | uWSGI stdout rotation noise — safe to ignore |
| `toolforge: command not found` / secrets missing inside `toolforge webservice python3.13 shell` | That debug shell has neither the `toolforge` CLI nor the `/run/secrets/wiki-polis/` mount the serving pod has. Fetch values on the bastion and pass them in via `read -rs VARNAME` (see "Exporting envvars manually" above), or run the work as a job, which *does* get the tool's envvars injected |
| Envvars empty in a script (`$DATABASE_URL` unset) | An interactive **bastion** shell gets no injected envvars — only jobs and the webservice do. Run one-off work with `toolforge jobs run … --wait`, as `v2/bin/phase-scheduler.sh` does |

---

## Environment variables reference

| Variable | Required | Description |
|---|---|---|
| `SECRET_KEY` | yes | Flask session signing key |
| `OAUTH_CLIENT_ID` | yes (prod) | Wikimedia OAuth consumer key |
| `OAUTH_CLIENT_SECRET` | yes (prod) | Wikimedia OAuth consumer secret |
| `OAUTH_REDIRECT_URI` | yes (prod) | Must match registered callback URL |
| `PARTICIAPI_BASE_URL` | yes | Internal URL of Particiapi (e.g. `http://10.x.x.x:8000`) — **must be encrypted (TLS) or loopback if `PARTICIAPI_SUB_SECRET` is set** |
| `PARTICIAPI_SUB_SECRET` | no | Shared master secret for cross-device identity binding; must be set on Particiapi as env var `PARTICIAPI_TRUSTED_SUB_SECRET` (config key `TRUSTED_SUB_SECRET`; the bare env name is ignored). Unset → anonymous-per-session. Only set it when the transport is encrypted (TLS) or loopback |
| `DATABASE_URL` | yes (prod) | SQLAlchemy DB URL; defaults to `sqlite:///dev.db` |
| `POLIS_SERVER_URL` | yes | Direct Polis server URL (e.g. `http://10.x.x.x:8001`) — required for conversation creation |
| `POLIS_ADMIN_EMAIL` | yes | Email of the Polis system account (created once on VPS) |
| `POLIS_ADMIN_PASSWORD` | yes | Password of the Polis system account |
| `POLIS_DATABASE_URL` | no | Direct Postgres connection for admin stats panel; leave blank to disable |
| `TOOL_REDIS_URI` | provided by Toolforge | Shared Toolforge Redis URL; used automatically for Flask-Limiter when `RATELIMIT_STORAGE_URI` is unset |
| `RATELIMIT_STORAGE_URI` | VPS/override only | Explicit Redis backend, for example `redis://<host>:6379/0`; production rejects non-Redis limiter storage |
| `RATELIMIT_KEY_PREFIX` | yes (prod) | Unique random Redis key namespace for this deployment, for example `wiki-polis:prod:<random>:` |
| `RATELIMIT_IDENTITY_SECRET` | yes (prod) | Random HMAC secret used to avoid storing raw client identities in shared Redis keys |
| `TRUST_PROXY_HEADERS` | VPS reverse proxy only | Set to `1` only when a Wikimedia VPS reverse proxy overwrites forwarding headers; Toolforge is detected automatically |
| `TRUSTED_HOSTS` | yes (prod) | Comma-separated allowed request hostnames, for example `wiki-polis.toolforge.org` |
| `ACCOUNT_ELIGIBILITY_URL` | optional | canivote **base URL** for the join-time eligibility gate; blank disables it (the default). The value is a base — `/check` is appended — and only conversations with a canivote policy id as their eligibility id are checked. |
| `LOKI_URL` | optional | HTTPS Loki push endpoint for central diagnostics logs |
| `LOKI_USERNAME` | optional | Basic-auth username for `LOKI_URL` |
| `LOKI_PASSWORD` | optional | Basic-auth password for `LOKI_URL` |
| `LOKI_LABELS` | optional | Low-cardinality Loki labels, e.g. `stack=toolforge`; `service=wiki-polis` is forced |
| `LOKI_QUEUE_SIZE` | optional | Async log shipping queue size; default `1000` |
| `LOKI_TIMEOUT` | optional | Loki POST timeout in seconds; default `2.0` |
| `WIKI_POLIS_ENV` | optional | Environment label for logs and staging-only operational gates, e.g. `staging` or `prod` |
| `STAGING_LOWER_REPORT_MINIMUMS` | no, staging only | Lowers the report's minimums for testing with a few users (#741): a figure from 3 responses, an opinion group from 3 members, intermediate opinion groups and the answer-pair tables from 3 participants (25 in production), a participant's own cross tables from 3 own responses (10), and no "fewer than 5" in the tables per opinion group, the flows' small moves or the opinion landscape's small boxes. Read only when the app runs as staging (`TOOL_NAME=wiki-polis-dev`, `WIKI_POLIS_ENV=staging`, or the staging host in `TRUSTED_HOSTS`); production ignores it, and `TOOL_NAME=wiki-polis` or `WIKI_POLIS_ENV=prod`/`production` switches it off whatever else is set. Any true value (`1`, `true`) switches it on at the next restart. Every results page and stored report built with it carries a "Test settings" banner. A report published while it was on keeps the lowered figures in its stored copy until a site admin regenerates it |
| `STATEMENT_SIMILARITY_URL` | optional | Full URL of the embedding sidecar's similarity endpoint, for example `http://<vps-private-ip>:8015/similarity`. Used only to score a rewording against its original. Unset or unreachable → the built-in score. (`EMBEDDING_SIDECAR_URL` is read only by the smoke test `microservice_smoke.py`, not by the app) |
| `STATEMENT_SIMILARITY_TIMEOUT` | optional | Seconds to wait for the sidecar; default `1.5` |
| `STATEMENT_DERIVATIVE_MIN_SIMILARITY` | optional | Below this score (0 to 1) a participant is asked to confirm a suggested rewording; default `0` = off |
| `STATEMENT_DUPLICATE_MIN_SIMILARITY` | optional | From this score on, the check before submitting shows the participant a similar existing statement; advice only; default `0` = off. Uses the built-in comparison, never the sidecar |
| `STATEMENT_SIBLING_MIN_SIMILARITY` | optional | The same, for a rewording compared with other rewordings of the same statement; default `0` = off. Uses the built-in comparison, never the sidecar |
| `XID_HASH_SECRET` | recommended (prod) | Key for the participant identifier sent to the voting service. Unset → `SECRET_KEY` is used. It is used only when an account is first seen: existing accounts keep the identifier they have |
| `PHASE6_RESULTS_CACHE_TTL` | optional | Seconds that result figures are kept in memory; default `30` |
| `TOOLSDB_POOL_TIMEOUT` | optional | Seconds to wait for a free ToolsDB connection; default `10` |
| `POLIS_PG_FALLBACK_MAX` | optional | Most Polis Postgres connections opened outside the pool when it is full; default: the pool size (`POLIS_PG_POOL_MAXCONN`) |
| `DEV_LOGIN_USER` | dev only | Bypasses OAuth in local dev; never set in production |
| `DEV_FAKE_LOGIN` | dev only | Set to `1` to show hardcoded test-user badges on the home page; never set in production |
| `STAGING_DEV_TOKEN` | staging only | HMAC secret for `/dev/login/<username>?token=...` on `wiki-polis-dev`; never set on production |
| `FLASK_DEBUG` | dev only | Enables debug mode; never set in production |
| `REMINDERS_BOT_EMAIL_USERNAME` | no | Wiki-mail login of the Proto bot account for participant reminders (#577), as a bot password name (the full login name the BotPasswords page shows, e.g. `Protowikibot@protowikibot-wikimail`; a bot password works on every wiki, wherever it was made). Set as a Toolforge secret. Unset → every test wiki-mail is a dry run, and "Send for real" to a consultation's staff (#576, super admins only, on the consultation's admin overview) is not available: it needs both logins, this one and the talk-page one, and `OAUTH_REDIRECT_URI` as an `https://` address with a plain host name, whose address is used for the links in the messages |
| `REMINDERS_BOT_EMAIL_PASSWORD` | no | The bot password for `REMINDERS_BOT_EMAIL_USERNAME` (Special:BotPasswords) with only the grant *Send email to other users*. The bot account itself needs a confirmed email address, or the wiki refuses every wiki-mail. Set as a Toolforge secret |
| `REMINDERS_BOT_TALK_USERNAME` | no | Talk-page login of the same bot account: a second bot password name (e.g. `Protowikibot@protowikibot-talkpages`). Set as a Toolforge secret. Unset → every talk-page post is a dry run |
| `REMINDERS_BOT_TALK_PASSWORD` | no | The bot password for `REMINDERS_BOT_TALK_USERNAME` with only the grants *Edit existing pages* and *Create, edit, and move pages* (a talk page may not exist yet). Set as a Toolforge secret |
| `REMINDERS_TEST_RECIPIENTS` | no | Comma-separated Wikimedia usernames that may receive test messages (`flask send-test-reminder`, the Reminder test section on `/site-admin`). Nobody else can receive anything while the bot is tested. Test sends work on every wiki the bot knows (`nlwiki`, `metawiki`), approved or not; this list is the guard. `REMINDERS_LIVE_WIKIS` is no longer read. Running `flask send-test-reminder` outside Toolforge (on a workstation, for a trial) also needs `MIGRATION_MODE=1`, or the app refuses to start without its Toolforge-only settings |
| `REMINDERS_PAUSED` | no | Emergency stop for `flask process-reminders` and for a super admin's staff dry run and "Send for real" (both are refused while it is set): any true value (`1`, `true`) makes the next run handle nothing, on every wiki. It is read when a run starts, so no deploy is needed, but a run that is already going doesn't see the change: to stop one, stop its job (`toolforge jobs delete <job>`, or end the shell command). What it already sent stays recorded; the rest stays `pending`. Reminders on approved wikis whose day passed while paused are recorded as `skipped_expired` by the next run; on other wikis they keep waiting for a super admin |
| `REMINDERS_EMAIL_DAILY_CAP` | no | Wiki-mails the batch may send per UTC day (default `5`; at most `20`; a value that is not a whole number counts as `5`). Wikimedia allows an unflagged bot 20 a day, 5 until the account is autoconfirmed. Over the cap, the least recently mailed go first; the rest are recorded as `not_sent_limit` and not retried. `flask process-reminders` exits 0 when done, 1 when a wiki was unknown or the bot was blocked, 2 when it refused (another run in progress, a trigger without `--by`), 3 when it broke off, for instance when it lost its run lock (it stops before the next message; what it sent stays recorded) |
| `REMINDERS_UNANSWERED_THRESHOLD` | no | The site-wide number for the "unanswered items" reminder (#602): it goes to people who have **more than** this many statements left to respond to, and its text says "more than" this number, never how many a person has left (default `5`; a value that is empty, not a whole number or below `5` counts as `5`, with an error in the log). Read when the app starts. How many a person has left is looked up in the Polis database when the reminder is due (`POLIS_DATABASE_URL` and `PARTICIAPI_SUB_SECRET` must be set, or nobody gets this reminder) and is not stored |

The earlier single bot login, `REMINDERS_BOT_USERNAME`/`_PASSWORD`, is no longer read. If it was set anywhere, remove it, and revoke its bot password on Special:BotPasswords so only the two narrower ones remain.
