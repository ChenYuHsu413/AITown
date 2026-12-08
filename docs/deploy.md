# Deploying AI Town

AI Town is a **single long-lived process**: FastAPI serves the UI and a
WebSocket feed while a background `asyncio` loop advances the simulation. It must
run on an **always-on container platform** (Railway, Fly.io, Render, a VPS) —
**not** a serverless/function platform, which would freeze or recycle the loop
between requests.

Cost stays low on free/hobby tiers because the sim **auto-suspends when no
browser is connected** (the clock freezes ~10 s after the last WebSocket
disconnects and resumes instantly on the next connection). Health probes and
REST polling never wake it — only a real WebSocket client does.

The container needs **no API keys and no database** to run. The first deploy
uses the built-in deterministic `MockProvider`: fully functional UI, **zero LLM
cost**. Real models and persistence are opt-in env vars you add later.

---

## What the image contains

- Base `python:3.12-slim`, dependencies from `requirements.txt` only.
- Runs as a non-root user.
- Startup respects the platform-injected `PORT`:
  `uvicorn backend.app.server:app --host 0.0.0.0 --port ${PORT:-8000}`.
- Health endpoint: `GET /healthz` → `{"ok": true}` (does not touch sim state).

Local sanity check before deploying (needs Docker):

```bash
docker build -t aitown .
docker run -p 8000:8000 aitown
# open http://localhost:8000  ·  curl http://localhost:8000/healthz
```

Or bring the app up together with the (future) database in one command:

```bash
docker compose up --build
```

> **This is container testing, not day-to-day dev.** Local development stays on
> `uvicorn backend.app.server:app` as always. Don't run the dev server and the
> container at the same time — they both bind `:8000` (and Compose also binds
> `:5432`) and will clash. By default the Compose `app` runs **stateless**
> (in-memory, mock LLM), identical to `docker run`; the Postgres service starts
> ready, and you opt into persistence by uncommenting `AI_TOWN_DB_URL` in
> `docker-compose.yml` (see "Adding Postgres later").

---

## Environment variables

All optional. **Set them only in the platform's env settings — never commit them
to the repo.** With none set, the app runs on the mock provider with no DB. This
table covers a first deploy; the full list (pacing, retry and timeout knobs) is in
the README's environment-variable table.

| Variable | Purpose | First deploy |
|---|---|---|
| `PORT` | Injected by the platform; the container already honors it | (automatic) |
| `AI_TOWN_LIVE` | `1` = use real LLM providers instead of mock | leave unset |
| `OPENAI_API_KEY` | OpenAI models (used when `AI_TOWN_LIVE=1`) | leave unset |
| `GEMINI_API_KEY` | Gemini models (used when `AI_TOWN_LIVE=1`) | leave unset |
| `AI_TOWN_DB_URL` | PostgreSQL+pgvector persistence; unset = in-memory. Takes `postgresql+asyncpg://…` or the provider's raw `postgresql://…?sslmode=require…` string as-is | leave unset |
| `AI_TOWN_RESUME` | `0` = ignore the last snapshot and start fresh at Day 1 (only relevant with a DB; default resumes) | leave unset |
| `ANTHROPIC_API_KEY` | Claude heads every chain when set: Haiku (`claude-haiku-5-5`) for cheap/normal tasks, Sonnet (`claude-sonnet-5-5`) for smart ones; every other provider stays behind it as fallback | leave unset |
| `AI_TOWN_BUDGET_USD` | Hard spend cap; once reached every call falls to the free mock (default `10`; `<=0` = no cap) | leave unset |
| `AI_TOWN_LANG` | `zh-TW` = the zh-native town: all knowledge and rule-layer text is written in Traditional Chinese at the source (no translation layer); default `en` | leave unset |
| `AI_TOWN_PACE_*` | Tempo overrides, see `backend/app/pacing.py` (e.g. `AI_TOWN_PACE_ORDINARY_EVERY=3`, `AI_TOWN_PACE_DIALOGUE_CAP=20`) | leave unset |

> Note: the live/mock split for the **server** is driven by `AI_TOWN_LIVE`; the
> `run_day.py` script uses a `--live` flag instead. Either way, mock is the
> default and costs nothing.

---

## Railway

1. Push this repo to GitHub.
2. On [railway.app](https://railway.app): **New Project → Deploy from GitHub
   repo** and pick the repo. Railway detects the `Dockerfile` and builds it.
3. Railway injects `PORT` automatically — no start-command override needed (the
   `Dockerfile` `CMD` already binds `0.0.0.0:${PORT}`).
4. Under the service's **Settings → Networking**, click **Generate Domain** to
   get a public HTTPS URL. Open it — the town loads over `https`, and the
   frontend automatically uses `wss://` for the WebSocket (see below).
5. (Optional) **Variables** tab → add any env vars from the table above. Redeploy
   to apply. For the first deploy, add nothing.

Health checks: Railway will hit `/` by default; you can point its healthcheck at
`/healthz` under Settings if you prefer a state-free probe.

---

## Fly.io

1. Install [`flyctl`](https://fly.io/docs/hands-on/install-flyctl/) and
   `fly auth login`.
2. From the repo root:

   ```bash
   fly launch --no-deploy
   ```

   Accept app name/region when prompted. Fly detects the `Dockerfile`. Say **no**
   to adding a database for now. This writes a `fly.toml`.
3. In `fly.toml`, make sure the internal port matches what the app binds. Fly
   sets `PORT=8080` by default, and the container reads it, so use:

   ```toml
   [http_service]
     internal_port = 8080
     force_https = true
     auto_stop_machines = true
     auto_start_machines = true
     min_machines_running = 0

   [[http_service.checks]]
     method = "get"
     path = "/healthz"
     interval = "30s"
     timeout = "5s"
   ```

   (Or set `internal_port = 8000` **and** add `[env] PORT = "8000"` — just keep
   the two in agreement.)
4. Deploy:

   ```bash
   fly deploy
   ```

5. `fly open` opens the public HTTPS URL. Set secrets later with
   `fly secrets set OPENAI_API_KEY=... AI_TOWN_LIVE=1` (secrets are stored by Fly,
   never in the repo).

> Fly's `auto_stop_machines`/`auto_start_machines` can idle the **machine** when
> there's no traffic and cold-start it on the next request — this is separate
> from the app's own in-process idle-suspend. Both are fine for a demo; see
> "Free-tier sleep" below for what a cold start means for sim state.

---

## WebSocket

Both Railway and Fly natively proxy WebSockets over TLS — nothing to configure.
The frontend already picks the right scheme:

```js
const ws = new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws');
```

So on an `https://` deployment it connects with `wss://` automatically. No code
change is needed for either platform.

---

## Adding Postgres later (persistence)

The first deploy is stateless (in-memory). To turn on event/memory persistence
and pgvector memory retrieval:

1. Add a Postgres service:
   - **Railway:** *New → Database → PostgreSQL* in the same project. Enable the
     `vector` extension (the app expects pgvector; use a pgvector-capable image
     if your provider doesn't ship the extension — locally that's
     `pgvector/pgvector:pg16`, see `docker-compose.yml`).
   - **Fly:** `fly postgres create` then `fly postgres attach <db-app>`.
2. Set `AI_TOWN_DB_URL` on the service. Either spelling works — the app
   normalizes it (`backend/app/db/url.py`): the scheme becomes the asyncpg one, and
   libpq's `sslmode` / `channel_binding` query parameters, which asyncpg would
   reject, are turned into its TLS settings:

   ```
   postgresql+asyncpg://USER:PASSWORD@HOST:5432/DBNAME
   postgresql://USER:PASSWORD@HOST/DBNAME?sslmode=require
   ```

3. Install the persistence deps if you slim them out later — they're already in
   `requirements.txt` (`sqlalchemy`, `asyncpg`, `pgvector`).
4. Redeploy. On boot the server runs `CREATE EXTENSION IF NOT EXISTS vector`,
   creates every table in `backend/app/db/models.py` (`simulation_runs`, `events`,
   `memories`, `llm_calls`, `world_snapshots`, `snapshot_archive`, `chapters`,
   `wishes`, `wish_attempts`, `daily_digests`, `relationship_deltas`, `public_objects`, and the legacy
   `translation_cache`) and switches memory retrieval to pgvector cosine search.
   Without `AI_TOWN_DB_URL` it stays fully in-memory, exactly as before.

---

## Supabase (managed Postgres + pgvector)

[Supabase](https://supabase.com) is a hosted Postgres with pgvector built in — a
zero-ops alternative to running your own database. It works with the same
`AI_TOWN_DB_URL` env var; only two things need care.

1. **Use the Session pooler connection string.** In the Supabase dashboard:
   **Project → Connect** (or **Settings → Database**) → **Connection string** →
   **Session pooler**. It looks like:

   ```
   postgresql://postgres.<project-ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres
   ```

   (The Session pooler on port `5432` is the right one for a single long-lived
   process like this app. The Transaction pooler on `6543` is for serverless and
   is *not* recommended here.)

2. **Paste it into `AI_TOWN_DB_URL`.** The scheme may stay `postgresql://` or be
   written `postgresql+asyncpg://`; the app accepts both:

   ```
   AI_TOWN_DB_URL=postgresql+asyncpg://postgres.<project-ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres
   ```

   The app detects a pooler host (`pooler.supabase.com`, or a Neon endpoint whose
   hostname contains `-pooler`) and automatically disables
   asyncpg's prepared-statement cache (`statement_cache_size=0`), which sidesteps
   the "prepared statement does not exist" error the pgbouncer-family pooler can
   otherwise throw. No config needed on your side; direct (non-pooler) Postgres is
   unaffected.

pgvector needs no manual setup — the app runs `CREATE EXTENSION IF NOT EXISTS
vector` on boot, and Supabase ships the extension. On first boot it creates all
the app's tables and (if a prior snapshot exists) resumes the town from it.

> **Free-tier caveats.** Supabase's free project **pauses after 7 days of
> inactivity** (any query resets the clock; a paused project must be restored
> from the dashboard before the app can connect) and the free tier has **no
> automatic backups** — don't put anything you can't afford to lose on it. Both
> are fine for a demo; move to a paid tier or a self-hosted Postgres for anything
> you want to keep.

---

## Neon (the live database)

The live town's database is a [Neon](https://neon.com) project: Postgres 17,
region `ap-southeast-1` (Singapore). The server still runs on your own machine —
`scripts\start.bat` on the desktop or the laptop — and both point at the same
database, so the town is wherever you open it. It moved here from the local
container on 2026-12-08 (run `222a9a17…` at Day 66 22:08).

1. **Use the direct connection string, not the pooled one.** In the Neon console:
   **Connect** → turn **Connection pooling** off. The hostname must *not* contain
   `-pooler`. This app is one long-lived process holding a handful of connections;
   it has no use for a pooler, and a direct connection keeps asyncpg's
   prepared-statement cache on. (If a `-pooler` host is ever used anyway, the app
   notices and turns the cache off, as it does for Supabase.)

2. **Paste the string into `.env` exactly as Neon gives it:**

   ```
   AI_TOWN_DB_URL=postgresql://<user>:<password>@ep-<name>.<region>.aws.neon.tech/<dbname>?sslmode=require&channel_binding=require
   ```

   `backend/app/db/url.py` turns it into what SQLAlchemy + asyncpg take. asyncpg
   knows neither query parameter: `sslmode` becomes its `ssl` argument, and
   `channel_binding=require` — which asyncpg cannot do — is honoured as a
   **verified TLS session** (system trust store, hostname checked), which gives
   the same guarantee that nobody sits between the server and the database.

3. **Nothing to set up for pgvector** — the app runs `CREATE EXTENSION IF NOT
   EXISTS vector` on boot (Neon ships 0.8.x).

`scripts/server_ctl.py` (`start.bat` / `stop.bat`) reads the same variable: for a
remote database it only checks that a connection opens, and **Docker is not
needed at all**. `AI_TOWN_NEON_URL` is a second name for the Neon string that only
`scripts/migrate_db.py` reads (as its default target); the server never looks at it.

> **One server at a time.** Two machines can each run a server, but not at the
> same moment: nothing yet stops two servers from writing the same run, and the
> one that snapshots last wins. Stop one (`scripts\stop.bat`) before starting the
> other.

> **Free-tier behaviour.** A Neon free project **scales to zero after 5 minutes
> without a connection** and wakes on the next one (the first query after a pause
> takes a moment longer). A running server holds its connections open, so the
> database stays awake for as long as the server is up — which is also what uses
> the allowance: **100 CU-hours per month**. Stop the server when nobody is
> watching and the compute stops being billed against it.

### Moving the database: `scripts/migrate_db.py`

```bash
python scripts/migrate_db.py              # DRY RUN: row counts on the source, state of the target, the steps
python scripts/migrate_db.py --execute    # dump -> restore -> verify
python scripts/migrate_db.py --check      # read-only: where would a server on the target resume?
```

`--from` / `--to` name the environment variables holding the two URLs (default
`AI_TOWN_DB_URL` → `AI_TOWN_NEON_URL`), so the same script moves the town back to
the local container or on to another provider. `--execute` refuses unless no
server answers on the port and the target's `public` schema holds none of the
project's tables. It then runs the dump / restore described under "Local
Postgres" below from the `pgvector/pgvector:pg17` image (this step needs Docker),
keeps the dump in `~/Documents/AITown-backups/` (`--backup-dir` or
`AI_TOWN_BACKUP_DIR` to change), and compares the two databases: `count(*)` of
every table, each run's latest snapshot (run, minute, payload hash), the
`archived` flags and the sequence positions. The source is opened read-only
throughout. It prints `host/dbname` only, never a URL.

---

## Local Postgres (cold backup; the live database until 2026-12-08)

The `aitown-pg` Docker container on the desktop held the live database from
2026-11-01 (when it moved off Supabase) until the move to Neon on 2026-12-08. It
is **kept, not deleted**: a frozen copy of the town as of Day 66 22:08, and the
place to move back to if Neon ever has to be left (`python scripts/migrate_db.py
--from AI_TOWN_NEON_URL --to <a variable holding the local URL>` into an emptied
database). The Supabase project stays **paused as a second, older off-site cold
backup** (its URL is kept, commented out, in `.env` — don't delete it). The
container is separate from the `db` service in `docker-compose.yml` (different
name, port and volume), so the two never clash.

Pointing `AI_TOWN_DB_URL` back at `127.0.0.1:5433` makes `start.bat` bring the
container up through Docker exactly as before — but the two databases diverge
from the moment a server writes to either, so don't run on the backup casually.

**Match the major version to the source.** The Supabase project runs Postgres
17, so the local container is `pgvector/pgvector:pg17`: `pg_dump` refuses a newer
server than itself, and a 17 dump restored into 16 can trip on newer syntax.

```bash
# one-time: a named volume (data survives container rebuilds) + the container
docker volume create aitown-pgdata
docker run -d --name aitown-pg --restart unless-stopped \
  -e POSTGRES_USER=aitown -e POSTGRES_DB=aitown -e POSTGRES_PASSWORD=<password> \
  -v aitown-pgdata:/var/lib/postgresql/data \
  -v <backup-dir>:/backup:ro \
  -p 127.0.0.1:5433:5432 \
  pgvector/pgvector:pg17
```

`--restart unless-stopped` brings the DB back by itself after a reboot (Docker
Desktop must start at login). Port `5433` on loopback only avoids clashing with
the compose `db` service on `5432`. Then in `.env`:

```
AI_TOWN_DB_URL=postgresql+asyncpg://aitown:<password>@127.0.0.1:5433/aitown
```

No pooler here, so the app keeps asyncpg's prepared-statement cache on.

**Dump / restore.** Run the client tools from the same image so their version
always matches. Dump the whole database (custom format) to a directory outside
the repo; restore only `public` — Supabase's own schemas (`auth`, `storage`,
`realtime`, `vault`, …) are platform plumbing owned by roles that don't exist
locally, and the app's tables only depend on the `vector` type in `public`:

```bash
# dump (read-only against the source); DBURL is a libpq URI (postgresql://...)
docker run --rm -e DBURL -v <backup-dir>:/backup pgvector/pgvector:pg17 \
  sh -c 'PGOPTIONS="-c default_transaction_read_only=on" \
         pg_dump -Fc -d "$DBURL" -f /backup/aitown-<date>.dump'

# check the archive before trusting it
docker exec aitown-pg pg_restore --list /backup/aitown-<date>.dump | grep "TABLE DATA public"

# restore into an empty database: extension first, then the public schema
docker exec aitown-pg psql -U aitown -d aitown -c "CREATE EXTENSION IF NOT EXISTS vector"
docker exec aitown-pg pg_restore -U aitown -d aitown -n public --no-owner --no-acl \
  --exit-on-error /backup/aitown-<date>.dump
```

After a restore, compare `count(*)` of every `public` table against the source
before pointing the server at it. The same dump restores back into Supabase (or
anywhere else) if the town ever has to move again.

**Cold backups.** Three frozen copies, none of them written to any more: the
`aitown-pg` container itself and the dump taken from it for the move to Neon
(`AITown-backups/aitown-20261208-0957.dump`, Day 66 22:08 of run `222a9a17…`),
and the paused Supabase project (Day 131 of run `f2024443…`). Fresh backups of
the live database are dumps of Neon with the same `pg_dump` command, kept outside
the repo.

---

## Snapshot & resume (surviving a restart)

Once `AI_TOWN_DB_URL` is set, the server persists a **full world snapshot**
(the clock, every agent's state / relationships / memories, the rumor chains, each
shop's takings, and the daily dialogue budget) to the `world_snapshots` table —
one upserted row per run. Snapshots are written at each in-sim day settlement,
about every 60 real seconds while the clock is advancing, and once more on a
graceful shutdown. All writes go through the same async queue as events, so the
simulation never blocks on the database.

On the next boot the server loads the latest snapshot and **continues that run
where it left off** (same `run_id`, so events and memories keep accumulating in
one timeline) instead of restarting at Day 1 06:00. Startup logs one line —
`[resume] restored from Day X HH:MM (run …)` or `[resume] fresh start`.

- A **graceful shutdown** loses nothing; a **hard kill** loses at most the ~60 s
  since the last periodic snapshot (it resumes from that one).
- Set **`AI_TOWN_RESUME=0`** to ignore the snapshot and force a fresh Day-1 run.
- Snapshots are **version-tolerant**: the payload carries a `schema_version`, and
  a snapshot that's missing a field (an older version, say) loads with that
  field's default rather than failing. A snapshot that can't be parsed at all is
  logged and skipped — a bad snapshot never blocks startup, it just falls back to
  a fresh start.

Without `AI_TOWN_DB_URL` the town is in-memory only, so a cold start still
restarts from Day 1 06:00 — expected for the stateless first deploy.

**Pausing writes a snapshot.** `POST /api/control {"cmd": "pause"}` persists the
frozen world through the same event-snapshot hook as a wish being born (counted
under `snapshots.event` in `/api/usage`). After a pause the snapshot always equals
the clock, so a stop that follows — graceful or not — loses nothing.

### Eras (archived runs)

An era is one run, closed for good. `simulation_runs.archived = true` makes it
read-only: a boot whose latest snapshot belongs to an archived run logs
`[resume] latest snapshot belongs to archived run … -- not continuing it` and
opens a new run at Day 1 instead. Replay is unchanged — `/api/runs` lists every
run (with its `archived` flag) and `/api/history?run_id=…` reads any of them.

```bash
python scripts/archive_run.py --run <run_id> --note "..."            # dry run
python scripts/archive_run.py --run <run_id> --note "..." --execute  # stop the server first
```

| run | era | span | state |
|---|---|---|---|
| `e6afdde6…` | Beta 紀元 | Day 1–106 | closed by note only (predates the flag) |
| `f2024443…` | 正式紀元 (formal era) | Day 1 06:00 – Day 132 00:30 | **archived**, read-only |
| `7b977300…` | 第二紀元 / 新紀元 (zh-native era) | Day 1 – Day 50 06:00 (started from the seed) | **archived**, read-only: zh-native text, Claude-first chain, narrative layer; the activation layer went live on D39–49 |
| `222a9a17…` | 第三紀元 (third era) | from Day 1 (ignited 2026-11-01, from the seed) | **live** — on Neon since 2026-12-08 (moved at Day 66 22:08) |

**Igniting a new era.** Archive the live run (above), then simply boot the server:
the latest snapshot belongs to an archived run, so it opens a new run at Day 1
and writes that run's first snapshot at once. From then on every restart resumes
the new run. The formal era's English knowledge keeps its translations in
`translation_cache`; the zh-native era writes Chinese at the source and never
calls the translator.

The formal era ran Day 1–131; the last 30 minutes of Day 132 are the boot
acceptance after the move to local Postgres (one wish grown, `9f33dbbb`). Its two
cold backups: the local dump `AITown-backups/aitown-supabase-20261101.dump`
(taken at Day 131 18:12, before that acceptance) plus a fresh local dump of the
archived state, and the paused Supabase project (frozen at Day 131 18:12).
