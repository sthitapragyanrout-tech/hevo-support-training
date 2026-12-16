# Deploying Hevo Support Training

Everything runs in Docker on one Linux server: the web app, background workers, Postgres,
Redis and nginx (which serves the frontend and handles HTTPS). Nothing outside this repo is
needed except Docker and a domain name.

## What the server needs

- Linux with **Docker Engine and the Docker Compose plugin** (`docker compose version` works).
- About **4 CPU / 8 GB RAM / 100 GB+ disk**. Videos take most of the disk.
- **Ports 80 and 443** free (or other ports; see *If the server already runs nginx*).
- A **domain name** pointing at the server, for HTTPS. You can try it by IP address first.

## First-time setup

```bash
git clone https://github.com/sthitapragyanrout-tech/hevo-support-training.git
cd hevo-support-training
cp .env.prod.example .env.prod
```

Edit `.env.prod`. At minimum, set:

| Setting | What to put |
|---|---|
| `DJANGO_SECRET_KEY` | Output of `python3 -c "import secrets; print(secrets.token_urlsafe(50))"` |
| `ALLOWED_HOSTS` | The domain, e.g. `training.example.com` (or the server IP for a trial) |
| `POSTGRES_PASSWORD` | A strong password, letters and digits only |
| `NGINX_SITE` | `https` if this stack handles HTTPS, `http` if something in front does |
| `OPENAI_API_KEY` | Only needed for practice tickets |

The app refuses to start without a proper secret key or `ALLOWED_HOSTS`, and says which is
missing.

Start everything, then create the database tables, the built-in roles and the first admin:

```bash
make prod-up                 # builds and starts all containers (first build takes a few minutes)
make prod-migrate            # creates tables and the six roles
docker compose -f docker-compose.prod.yml --env-file .env.prod run --rm web \
  python manage.py createsuperuser
```

Open the site and sign in as that admin. Everyone else is created from **Admin → Users**
(no self sign-up). New people get a temporary password and must change it at first sign-in.

Check it's healthy: `curl http://<server>/healthz` should return `{"ok": true}`.

## HTTPS

**Option A: this stack serves HTTPS.** Put the certificate files in `deploy/nginx/certs/`:
`fullchain.pem` (the certificate plus chain) and `privkey.pem` (the key). Set
`NGINX_SITE=https` and `USE_HTTPS=true`, then `make prod-up`. Port 80 redirects to 443. For a
free certificate, get one with certbot on the server (`certbot certonly --standalone -d <domain>`
while the stack is stopped) and copy or symlink the two files from `/etc/letsencrypt/live/<domain>/`.
These files are gitignored.

**Option B: something in front already handles HTTPS** (a load balancer, or the company's own
nginx). Keep `NGINX_SITE=http` and `USE_HTTPS=true`. The proxy in front must send
`X-Forwarded-Proto: https` and the original `Host` header.

**Trial by IP address, no certificate yet:** set `NGINX_SITE=http` and `USE_HTTPS=false`, and put
the IP in `ALLOWED_HOSTS`. Sign-in cookies are then not marked secure, so switch to A or B
before real users arrive.

## If the server already runs nginx (or something uses ports 80/443)

In `.env.prod`, move this stack off ports 80/443 and keep it reachable only from the server
itself:

```ini
NGINX_SITE=http
BIND_ADDRESS=127.0.0.1
HTTP_PORT=8080
HTTPS_PORT=8443
```

Then add a site to the existing nginx that proxies the domain to `http://127.0.0.1:8080`,
passing `Host`, `X-Forwarded-For` and `X-Forwarded-Proto`, with `client_max_body_size 1100m;`
(video uploads). That nginx handles HTTPS (Option B above).

## If the server already has a Postgres

Possible, but the bundled one is simplest. To use an existing one, create a database and user
there, remove the `postgres` service and its `depends_on` entries from
`docker-compose.prod.yml`, and set `DATABASE_URL: postgres://user:pass@host:5432/dbname` in the
`x-app` environment block instead of the line built from `POSTGRES_*`.

## Debug Lab (optional)

Debug Lab is a separate Flask app, in its own private repo, where interns build Hevo pipelines on
practice databases and investigate the incidents that break them. It keeps its own sign-in
(intern sign-up, plus a trainer login at `<its address>/admin/login`) and its own data (a SQLite
file and screenshots). It never reads this app's database.

It needs to reach the practice databases, so it runs wherever those are reachable:

- **On another server** (one inside the practice databases' network): it's set up there with
  its own files. Here, only add its address to `.env.prod`, e.g.
  `DEBUG_LAB_URL=http://<that server>/training/`, and restart `web`. "Debug Lab" then appears
  in everyone's navigation and opens it in a new tab.
- **On this server, on its own port** (what we use): Debug Lab's repo is cloned into
  `/opt/hevo-support-training/debug-lab` and runs as its own Compose project on port 8093,
  without touching this stack or any other nginx:
  `cd /opt/hevo-support-training/debug-lab && DEBUG_LAB_BIND=0.0.0.0 docker compose -f deploy/docker-compose.debug-lab.yml up -d --build`.
  Check with `curl -s http://127.0.0.1:8093/health`. Port 8093 must be open in the security
  group. Then here, in `.env.prod`: `DEBUG_LAB_URL=http://<this server>:8093/` and restart `web`.
  Nothing uses host ports 8090 or 8092 (8090 is only inside Debug Lab's container).
- **On this server**, as one more container served at `/debug-lab/`, if this server can reach
  the practice databases. Steps below.

**Turn it on here** (with `P="docker compose -f docker-compose.prod.yml --env-file .env.prod"`):

1. Check out its repo next to this one (so `../debug-lab` from here), with a read-only deploy
   key. Use another path by setting `DEBUG_LAB_DIR` in `.env.prod`.
2. Create `.env.debuglab` in this folder (same place as `.env.prod`, never committed) from
   Debug Lab's own `.env.example`. At least set `SECRET_KEY` (two workers share sessions, so it
   must be set), `ADMIN_USERNAME` with `ADMIN_PASSWORD_HASH`, `SIGNUP_CODE` (otherwise anyone who
   can open the site can sign up), and `PUBLIC_BASE_URL=http://<server>/debug-lab` (Hevo calls
   the mock REST API there). `DATABASE`, `UPLOAD_DIR`, `HOST` and `PORT` are set by the
   container; leave them out. `chmod 600 .env.debuglab`.
3. In `.env.prod` add `COMPOSE_PROFILES=debuglab` and `DEBUG_LAB_URL=/debug-lab/`.
4. Build and start it: `$P build debug-lab && $P up -d`, then `$P restart nginx` (nginx reads
   its `/debug-lab/` route at start).
5. Check: `curl localhost:<port>/debug-lab/health` returns `{"ok": true}`.

**Update it** after its repo changes: `git -C ../debug-lab pull`, then
`$P build debug-lab && $P up -d debug-lab`. Its data volume is kept.

**What it needs from the network** (wherever it runs):

- **Outbound** to the practice databases (MySQL 3306, PostgreSQL 5432, SQL Server 1433,
  MongoDB 27017), to Hevo's API and to Snowflake (HTTPS).
- **Inbound** to its `/mock/` path from Hevo's region IPs (shown on Hevo's source pages), for
  the REST API exercises. If the site is limited to the VPN, those IPs still need access.
- Interns type database admin passwords into it, so **serve it over HTTPS or the VPN only**
  before real interns use it.

Here, it's limited to 400 MB memory and half a CPU, matching its own systemd unit. `backup.sh`
adds `debuglab-<time>.tar.gz` (a consistent copy of the SQLite file plus the screenshots) while
it runs. To restore, stop `debug-lab`, put both back into the volume, start it. Its AI review
sends write-ups and screenshots to Anthropic; leave `ANTHROPIC_API_KEY` empty until a company
key is approved. Without `COMPOSE_PROFILES=debuglab` nothing about it runs here, and
`/debug-lab/` answers 502.

Needs Docker Compose 2.24 or newer (`docker compose version`), for the optional
`.env.debuglab`.

**Connect it to courses** (optional; needs a Debug Lab version with the onboarding
integration). Without this, Debug Lab is only a link and Debug Lab activities never hold a
lesson up. With it, people open Debug Lab from the tool already signed in, Debug Lab reports
each intern's incidents back, a Debug Lab activity completes once every incident switched on for
its source and part is submitted, and trainers' grades show on the learner pages (and count in
the course score if a course gives Debug Lab a certificate weight).

1. Make one shared secret: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`.
2. Here, in `.env.prod`: `DEBUG_LAB_SECRET=<it>`, then `make prod-up` (restarts `web`).
3. In Debug Lab's `.env`: `ONBOARDING_SECRET=<it>` and `ONBOARDING_URL=<this app's address, as
   Debug Lab can reach it>`, then restart Debug Lab. Optionally `SSO_ONLY=1` once every intern
   comes through the tool.
4. Check: open a lesson with a Debug Lab activity, click "Open Debug Lab", and you arrive signed
   in. A submitted incident shows on the lesson within a minute or so.

**Course.** Debug Lab gets its own course (its own card on My courses):
`docker compose -f docker-compose.prod.yml --env-file .env.prod run --rm web python manage.py build_debug_lab_course --dry-run`,
then again without `--dry-run`. It makes a draft "Debug Lab" course with a "Start here" module
(readings that open Debug Lab's handbook, destination and helper pages, signed in, through
`/api/v1/debug-lab/launch/?page=guide|destination|helper`), then a "Level 1: Debug with logs and docs" module
and a "Level 2: Debug with internal tools" module, each with a lesson per source holding its Debug Lab
activity. `--sources mysql,postgres` limits the sources, `--in-order` makes lessons go in order,
and `--replace` archives an existing Debug Lab course nobody is enrolled in and builds it again. Review it in Studio, publish, then enrol the interns.
Trainers open Debug Lab's trainer pages, signed in, from Admin (the rail's "Debug Lab: Trainer
view", or "Open Debug Lab" on the dashboard).

**Scores.** Learner pages and the dashboard show a staff-only points scorecard: course points
(quizzes, practice tickets and rated items, raw points) + Debug Lab points (trainer grades) =
total, and total % = points secured / points possible. Debug Lab reads each intern's course
points from `/api/v1/debug-lab/scorecards/` (signed with the same secret) for its own admin
scoreboard.

Debug Lab sends results to `/api/v1/debug-lab/results/` on this app, so when it runs on another
server, that server must be able to reach this one. Each report is signed with the secret and
refused if it's more than 5 minutes old; keep the secret only in the two `.env` files.

## Updating to a new version

```bash
git pull
make backup                  # always back up before changing the database
make prod-up                 # rebuilds and restarts what changed
make prod-migrate            # applies database changes (safe to run when there are none)
```

To roll back: `git checkout <previous commit>`, `make prod-up`, and if the update changed the
database, restore the backup taken just before (below).

## Backups

`make backup` (or `./deploy/backup/backup.sh`) writes to `backups/`:
`db-<time>.dump` (the database) and `media-<time>.tar.gz` (videos and attachments). It keeps 14
days. Run it nightly from cron:

```cron
30 1 * * * cd /path/to/hevo-support-training && ./deploy/backup/backup.sh >> backups/backup.log 2>&1
```

**Copy `backups/` somewhere off this server** (another host or object storage). A backup on
the same disk is lost with the disk.

Restore the database from a dump (this replaces the current data):

```bash
COMPOSE="docker compose -f docker-compose.prod.yml --env-file .env.prod"
$COMPOSE stop web worker-media worker-sim beat
$COMPOSE exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' \
  < backups/db-<time>.dump
$COMPOSE start web worker-media worker-sim beat
```

Try a restore once on a spare machine. An untested backup may not work when you need it.

## Day to day

| Task | Command |
|---|---|
| See logs | `make prod-logs` |
| Restart everything | `make prod-up` |
| Stop everything | `make prod-down` (data is kept in Docker volumes) |
| Django shell | `make prod-shell` |
| Health | `curl http://<server>/healthz` |

Containers restart on their own after a crash or a reboot, as long as Docker starts on
boot (`sudo systemctl enable docker`).

## What is not set up yet

Known gaps, fine for a pilot, worth doing before a large cohort:

- **No monitoring or alerts.** Point an uptime checker at `/healthz`. There is no error tracking
  (such as Sentry) yet; errors are in `make prod-logs`.
- **Backups are local only** until you copy them off the server, and restore hasn't been drilled.
- **Notifications are in-app only**; no email is sent.
- **The Dashboard** is fine for one cohort but slows down past several hundred learners.
- **Zendesk import stays off** until data-protection sign-off (`docs/simbot.md`).
- **Certificates use the interim course score** until the final scoring model is agreed
  (`docs/scoring-open-questions.md`).

## Don't

- Don't commit `.env.prod`, certificates or backups (all are gitignored).
- Don't copy a development database to the server. Start empty and create real accounts.
- Don't set `SIMBOT_LLM=fake` in production (the app refuses to start with it).
