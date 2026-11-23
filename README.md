# CommerceLake

An e-commerce data engineering platform (portfolio project). It brings in shop data
(orders, customers, products, payments), checks and cleans it, stores it in a
warehouse, and shows it on dashboards.

> Status: **feature-complete MVP.** Sources → ingestion → validation → dbt warehouse →
> sales & customer analytics, with monitoring, alerts, retry and reprocessing. A web app,
> Metabase dashboards, a REST API with roles, 270+ backend tests, 15 browser tests and CI.

![Sales dashboard](docs/screenshots/02-sales.png)

**Docs:** [architecture](docs/architecture.md) · [data model / ERD](docs/data-model.md) ·
[data dictionary](docs/data-dictionary.md) · [metric definitions](docs/metrics.md) ·
[API](docs/api.md) · [demo script](docs/demo-script.md) ·
[demo video](docs/demo/commercelake-demo.webm) · [benchmark](docs/benchmark.md) ·
[screenshots](docs/screenshots/) · use case spec: `CommerceLake_Use_Case_Specification_with_Diagrams.docx`

## What runs

| Service | URL | What it does |
|---|---|---|
| Web app (Next.js) | http://localhost:3001 | Dashboards, explorer, pipelines, quality, sources, users |
| API (FastAPI) | http://localhost:8000/docs | Our backend |
| Prefect | http://localhost:4200 | Runs and records pipelines |
| Metabase | http://localhost:3000 | Business dashboards |
| PostgreSQL | localhost:5432 | Metadata + all data layers |
| Mock shop API | http://localhost:8001/docs | Fake "outside" source (needs `X-API-Key`) |

## Quick start

Needs: Docker (with Compose), Make.

```bash
cp .env.example .env      # then change the passwords; `make keys` makes JWT_SECRET
make up                   # build and start everything
make health               # -> {"status":"ok","database":"ok"}
make admin EMAIL=you@example.com NAME="Your Name"   # first admin (asks for a password)
make data                 # create the fake shop data
make sources              # register + test the CSV and API sources
make ingest               # load all datasets from CSV into raw + validate (via Prefect)
make ingest SOURCE=shop_api
make runs                 # see what happened
make quality              # data quality per validation run
make quarantine DATASET=orders   # the bad records and why
make incremental          # load only what changed since the checkpoint
make transform            # rebuild staging + warehouse with dbt
make pipeline             # incremental load + validate + transform (what the scheduler runs)
make demo-users           # local logins for the web app (demo.admin@example.com, ...)
make metabase             # Metabase: warehouse connection + Sales/Customers dashboards
```

Then open **http://localhost:3001**.

**Upgrading an existing `.env`:** copy any new lines from `.env.example` into your
`.env` (Step 3: `SHOP_API_KEY`, `MOCK_API_*`; Step 5: `MOCK_API_AS_OF`, `SCHEDULE_*`;
Step 7: `JWT_SECRET`, `ACCESS_TOKEN_MINUTES`, `REFRESH_TOKEN_DAYS`, `COOKIE_SECURE`,
`READER_PASSWORD`, `FRONTEND_ORIGIN`). `make keys` prints fresh random values.

Metabase takes about 1 minute to start the first time.

## Data layers

All data lives in the `commercelake` database, one schema per layer:

```
source --> raw --> staging --> warehouse --> dashboards
            |
            +--> quarantine   (records that failed validation)

meta = sources, pipeline runs, checkpoints, quality results
```

## Synthetic data

`make data` writes 7 CSV files to `data/source/csv/` (this folder plays the role of the
"outside" shop system):

| File | Key columns |
|---|---|
| products | product_id, name, category, brand, price |
| customers | customer_id, name, email, segment, country, city, created_at |
| orders | order_id, customer_id, order_date, status, currency, discount_amount |
| order_items | order_item_id, order_id, product_id, quantity, unit_price, created_at |
| payments | payment_id, order_id, amount, method, status, payment_date |
| refunds | refund_id, order_id, refund_amount, reason, status, refund_date |
| inventory | product_id, available_quantity, snapshot_date |

Most tables also have `updated_at` for incremental loading. Order items use
`created_at` (they never change), inventory uses `snapshot_date`.
Timestamps are UTC (ISO 8601, ending in `Z`). Money is EUR with 2 decimals.

**Rules the data follows:** orders come after the customer signs up; a successful
payment = sum of items − discount; a refund is never more than the payment; order IDs
grow with time; a few loyal customers place many orders.

**Bad rows on purpose:** about 2% extra rows per table break a rule (missing ID,
duplicate row, unknown customer or product, invalid date, negative amount, text in a
number column). Every one is listed in `_manifest.json`, so tests can check that
validation finds exactly these rows. Use `--bad-rate 0` for clean data.

Same `--seed` gives byte-identical files. See all options:
`python -m commercelake.generator --help`.

## Ingestion (Step 3)

```
source (CSV folder / mock API)
   │  connector.extract()  → batches of records
   ▼
raw.<dataset>   payload (JSONB, exactly as received) + record_key + record_hash
                + source_location/position + run_id
data/raw/<source>/<dataset>/run=<id>/part-*.jsonl   (copy of what came in)
meta.pipeline_runs   one row per run: status, rows read/stored, duration, error
```

- **All-or-nothing:** all rows of a run are written in one transaction. A failed run is
  recorded as `failed` and leaves no rows and no files behind, so a retry is safe.
- **Raw is append-only:** running twice stores the data twice. Duplicates are removed
  later, in staging.
- **Bad rows are kept** in raw on purpose. Validation (next step) decides what to do.
- **No secrets in the database:** an API source stores the *name* of the env var
  (`api_key_env: SHOP_API_KEY`), never the key.
- A source must pass `sources test` before it can be ingested.

CLI (inside the api container: `docker compose exec api python -m commercelake.cli ...`):

```
sources add NAME --type csv|api --config '{...}'
sources list | sources test NAME
ingest SOURCE [--incremental] [--dataset orders ...] [--no-prefect] [--skip-validation]
validate SOURCE [--dataset orders ...] [--run RUN_ID]
retry RUN_ID
runs [--limit 20]
checkpoints
freshness [--max-age-hours 24]
schedule SOURCE [--every-minutes 60]
quality [--run VALIDATION_ID]
quarantine [--dataset orders] [--limit 20]
```

**Try a failure:** turn the mock API "off", ingest, turn it on, ingest again:

```bash
curl -X POST -H "X-API-Key: $SHOP_API_KEY" "localhost:8001/_admin/outage?down=true"
docker compose exec api python -m commercelake.cli ingest shop_api --dataset orders
curl -X POST -H "X-API-Key: $SHOP_API_KEY" "localhost:8001/_admin/outage?down=false"
docker compose exec api python -m commercelake.cli ingest shop_api --dataset orders
make runs
```

## Validation (Step 4)

```
raw.<dataset> ──► rules (validation/rules.py) ──► valid      (raw row + successful validation)
                                              └─► quarantine.records  (raw_id + payload + issues)
                                                  meta.quality_results (checked/failed per rule)
```

- **Rules are data:** one contract per dataset in `validation/rules.py` (required, type,
  allowed values, min amounts, timestamps, references to parent datasets).
- **4 kinds of checks:** field checks, duplicates (first copy wins), references
  (e.g. `orders.customer_id` must be a valid customer), and an alarm: more than 10% bad
  records marks the validation run `failed`.
- **Every problem is listed**, with the bad value, so a record can be fixed in one go.
- **Raw is never changed.** A raw row is *valid* when its ingestion run has a successful
  validation and the row is not in quarantine (`is_valid_clause()` in
  `pipelines/validate.py`).
- **Parents first:** products and customers are validated before orders, orders before
  items/payments/refunds. `make ingest` does this order for you.
- Re-validating (`make validate`, e.g. after changing a rule) replaces the old quarantine
  entries for that run and keeps the history in `meta.validation_runs`.

With the generated data, validation finds exactly the 351 bad rows listed in
`_manifest.json` (a test checks this).

## Incremental loading (Step 5)

```
historical:   read everything                     ─┐
incremental:  read cursor >= checkpoint            ├─► raw ─► validate ─► success?
                                                   ─┘                       │ yes
                         checkpoint = max cursor of the VALID records ◄─────┘ (same transaction)
```

- **Checkpoint rules** (`core/checkpoints.py`): moves only after ingestion **and**
  validation succeed (same transaction), only forward, and only from valid records,
  so a bad or future date can never push it past real data.
- **Inclusive boundary (`>=`):** records at exactly the checkpoint time are read again,
  so nothing that shares a timestamp is missed. The few duplicate rows are removed in
  staging. (Inventory's cursor is a date, so its latest weekly snapshot is re-read.)
- **Retry** (`make retry RUN=<id>`): re-runs a failed run with the same mode. A failed run
  left no data and did not move the checkpoint, so the retry reads from the same point.
  Linked in `meta.pipeline_runs` (`attempt`, `retry_of_run_id`). Max 5 attempts.
- **Freshness** (`make freshness`): age of the newest successfully validated load per
  dataset: `fresh`, `STALE` (older than 24 h) or `NEVER`.
- **Scheduler** (`make schedule`): a Prefect deployment that runs incremental loads every
  `SCHEDULE_EVERY_MINUTES` (off by default; needs a historical load first).

**Try it with the "time machine"** — the source can show the shop as of a date:

```bash
make data AS_OF=2026-09-30   # the shop on 30 September
make ingest                  # historical load; checkpoints are set
make data                    # time moves to 31 October: new AND changed records
make incremental             # loads only the changes (e.g. ~500 of 4,080 orders)
make checkpoints
```

For the API source use `make clock AS_OF=2026-09-30` and `make clock` instead of
`make data`.

## Warehouse with dbt (Step 6)

```
raw.<dataset>  ──►  staging.stg_<dataset>          ──►  warehouse (star schema)
(every version,     valid rows only, LATEST version      dim_customer  dim_product  dim_date
 bad rows too)      per key, real types                  fact_orders  fact_order_items
                                                         fact_payments  fact_refunds
                                                         fact_inventory_snapshot
```

- **Staging** (`dbt/models/staging`): keeps only valid raw rows (the same rule as
  `is_valid_clause()`, in the `valid_raw` macro), keeps the newest version of each
  business key (`row_number() ... order by updated_at desc`), and casts JSON text to real
  types (`numeric(12,2)`, `timestamptz`, `int`).
- **Warehouse** (`dbt/models/warehouse`): facts point at dimensions; revenue is defined
  once, in `fact_orders`:
  `net_revenue = items − discount − refunds` for completed/processing orders, else 0.
  Dates are converted in UTC.
- **Tests on every build:** unique/not-null keys, every fact row points at a real
  dimension row, allowed values, and business rules across tables (paid = order total,
  refunds ≤ paid, revenue ≥ 0) that record-by-record validation cannot see.
- **Only after a fully successful load:** `make pipeline` (and the scheduler) transform
  only when every dataset loaded and validated, so the warehouse never mixes new orders
  with old items. Each build is recorded in `meta.transform_runs` (`make transforms`).
- Staging and warehouse are built as tables + `ANALYZE` (views over JSON made Postgres
  choose a 20× slower join plan). One transform at a time (Postgres advisory lock).
- Alembic manages `meta`, `raw`, `quarantine`; dbt owns `staging` and `warehouse`.

**Atomic builds:** the app's transform builds into `staging__build` / `warehouse__build`
and swaps them in (one transaction) only when every model and test passed. A failed build
leaves the live warehouse untouched. (`make dbt` by hand builds straight into the live schemas.)

**Marts** (`dbt/models/marts`): `mart_sales_daily`, `mart_product_sales`,
`mart_customer_monthly`, `mart_customer_cohorts`, pre-aggregated for the dashboards and
tested against the facts. Surrogate keys (`customer_key`, `product_key`, `date_key`) are
deterministic. See [docs/data-model.md](docs/data-model.md) and [docs/metrics.md](docs/metrics.md).

Useful: `make transform` (quiet, one summary line), `docker compose exec api python -m
commercelake.cli transform --verbose` (every model and test), `make dbt ARGS="test --select
fact_orders"` (any dbt command).

## Backend API (Step 7)

Swagger docs: http://localhost:8000/docs (log in with `POST /auth/login`, then click
**Authorize** and paste the `access_token`). The routers call the same functions as the
CLI; there is no business logic in them.

**Users and roles.** Everyone logs in with their own account (email + password).

| Role | Can |
|---|---|
| viewer | read everything (runs, quality, warehouse SQL, CSV export) |
| operator | + test sources, start pipelines, retry, transform |
| admin | + register sources, see raw quarantine data, manage users and roles |

First admin: `make admin EMAIL=you@example.com NAME="Your Name"` (asks for the password).
After that, admins create users in the API: the server makes a temporary password,
shown once, and the user must change it at first login.

**How login works.**
- `POST /auth/login` → a JWT **access token** (15 min) in the body + a **refresh
  token** (7 days) in an `httpOnly`, `SameSite=Strict` cookie that only `/auth/*` gets.
  Send `Authorization: Bearer <access token>`; get a new one with `POST /auth/refresh`.
- Passwords: Argon2id hashes only, 12+ characters. 5 wrong tries lock the account for
  15 minutes. "Unknown email" and "wrong password" give the same answer.
- The role is read from the **database** on every request (the token holds only the
  user id and a version). So a role change works on the next request, and
  deactivation, password change or password reset end all the user's logins at once.
- Refresh tokens are stored as SHA-256 hashes and replaced on every use. If an old one
  is used again (someone copied it), that whole login is ended.
- An admin cannot change their own role or deactivate themselves, and the last active
  admin cannot be removed. Every change is in `meta.audit_log` (`GET /audit-log`).
- Fail closed: without a `JWT_SECRET` of 32+ characters, login and every protected
  endpoint answer 503.

| Method | Path | Role | What |
|---|---|---|---|
| GET | `/health` | public | database + schemas OK |
| POST | `/auth/login`, `/auth/refresh`, `/auth/logout` | public | sessions |
| GET / POST | `/auth/me`, `/auth/change-password` | logged in | own account |
| GET / POST | `/users` | admin | list / create (returns a temporary password) |
| PATCH | `/users/{id}` | admin | change `role` and/or `is_active` |
| POST | `/users/{id}/reset-password` | admin | new temporary password |
| GET | `/audit-log` | admin | who changed what |
| GET / POST | `/sources` | viewer / admin | list (secrets hidden) / register |
| POST | `/sources/{name}/test` | operator | connection test |
| GET | `/runs`, `/runs/{id}` | viewer | pipeline runs (filters: source, dataset, status) + validation |
| POST | `/runs/{id}/retry` | operator | retry a failed run (waits for the result) |
| GET | `/checkpoints`, `/freshness` | viewer | incremental bookmarks, data age |
| GET | `/validation-runs`, `/quality/results` | viewer | data quality |
| GET | `/quarantine` | viewer | bad records + reasons (raw payload only for admin: personal data) |
| POST | `/pipeline/run` | operator | load (+ validate + transform) in the background → 202 |
| POST | `/transform` | operator | dbt build in the background → 202 |
| GET | `/transform-runs` | viewer | dbt builds |
| GET | `/warehouse/tables` | viewer | staging + warehouse tables and columns |
| POST | `/warehouse/query` | viewer | one read-only SELECT, JSON or CSV |
| GET | `/warehouse/export/{schema}/{table}.csv` | viewer | table download (max 100,000 rows) |

Lists take `?limit=` (default 50, max 500) and `?offset=`, newest first.

```bash
TOKEN=$(curl -s -X POST localhost:8000/auth/login -H 'Content-Type: application/json' \
  -d '{"email": "you@example.com", "password": "..."}' | python3 -c \
  "import json,sys; print(json.load(sys.stdin)['access_token'])")
A="Authorization: Bearer $TOKEN"
curl -s -X POST localhost:8000/users -H "$A" -H 'Content-Type: application/json' \
  -d '{"email": "ana@example.com", "full_name": "Ana Tamm", "role": "operator"}'
curl -s -X PATCH localhost:8000/users/2 -H "$A" -H 'Content-Type: application/json' \
  -d '{"role": "viewer"}'
curl -s -X POST localhost:8000/pipeline/run -H "$A" -H 'Content-Type: application/json' \
  -d '{"source": "shop_csv", "mode": "incremental"}'
curl -s -X POST localhost:8000/warehouse/query -H "$A" -H 'Content-Type: application/json' \
  -d '{"sql": "select status, count(*), sum(net_revenue) from fact_orders group by 1"}'
curl -s -OJ localhost:8000/warehouse/export/warehouse/fact_orders.csv -H "$A"
```

**Why the SQL endpoint uses its own database role.** The app's database user is a
superuser. "Read-only mode" does not stop a superuser from reading server files
(`pg_read_file`) or personal data in `raw`, and `SET ROLE` can be undone with
`set_config()`. So queries run as `commercelake_reader` (migration 0005, own connection
pool): it can only `SELECT` from `staging` and `warehouse`, it is read-only by default, it
cannot create temp tables, and it stops queries after 5 seconds. Default privileges keep
dbt's rebuilt tables readable. The text checks (one statement, starts with SELECT/WITH)
only give friendlier errors; the role is the real protection, and the tests attack it
directly.

**Known limitations (API).** Logout ends the refresh token; an access token already handed
out still works until it expires (max 15 minutes). Login attempts are limited per
account, not per IP address. Background jobs use FastAPI `BackgroundTasks`: if the API restarts
during a job, the job stops; on the next start runs older than `STUCK_RUN_MINUTES` are
marked failed (and can be retried). A real queue would resume them instead. API-started
runs are recorded in `meta.*` but do not show in the Prefect UI. The SQL check refuses any `;` inside the query, even one inside a text value.
Migration 0005 sets the reader's password once. If you change `READER_PASSWORD` later, run
`docker compose exec api sh -c "alembic downgrade 0004 && alembic upgrade head"`.

## Ingestion settings, alerts, recovery

- **Per-source settings (UC-03):** datasets to load (parents are required: orders needs
  customers), default mode and schedule. Sources page → *Configure ingestion*, or
  `cli sources configure shop_csv --dataset customers --dataset orders --schedule-minutes 60`.
  Pipelines and the scheduler use them when nothing else is given.
- **Alerts (Notification Service):** failed loads, failed validations, failed builds,
  stale data and interrupted runs are recorded in `meta.alerts`, then delivered:
  `ALERT_CHANNEL=log` (default, a warning line in the log) or `webhook` (JSON POST to
  `ALERT_WEBHOOK_URL`, e.g. a Slack-style hook). A failed delivery is kept with the reason.
  One open stale-data alert per dataset until it is acknowledged (Monitoring page).
- **Retry rebuilds:** a successful retry rebuilds the warehouse when every dataset of the
  source is good again (Workflow C). Runs left `running` by a restart become retryable.
- **Reprocess (Workflow D):** after fixing a rule, *Data quality → Reprocess* (or
  `make reprocess`) re-validates runs that have quarantined records and rebuilds.

## Web app and BI

- **Web app** (`frontend/`, Next.js 16 + Tailwind + Recharts): Overview, Sales, Customers
  (cohorts), Dataset explorer, Pipelines (run details + retry), Data quality, Sources,
  Monitoring, Users & audit log, Account. Access token in memory only; refresh in an
  httpOnly cookie; the backend enforces every role. Dev: `cd frontend && npm install && npm run dev -- -p 3001`.
- **Metabase:** `make metabase` (set `MB_ADMIN_EMAIL` / `MB_ADMIN_PASSWORD`) connects
  Metabase to the warehouse **as the read-only role** and creates the *CommerceLake · Sales*
  and *CommerceLake · Customers* dashboards with date and segment filters. Idempotent.
- **Benchmark:** `make benchmark` → [docs/benchmark.md](docs/benchmark.md).

## Tests

```bash
pip install -e ".[dev]"
make test         # all tests; database tests use a separate "<db>_test" database
make test-unit    # only tests that need no database
```

Database tests are skipped automatically if Postgres is not running.

Browser tests (Playwright, against the running stack): `make demo-users && make e2e`.
CI (`.github/workflows/ci.yml`): ruff + all pytest tests on a Postgres service, and
lint + typecheck + build of the web app, on every pull request.

## Known limitations

- The SQL check refuses any `;` inside a query, even inside a text value.
- Two browser tabs refreshing at the same moment can trip refresh-token reuse
  detection and sign that login out (safe, but annoying).
- Single Postgres for metadata and warehouse; DuckDB and MinIO from the suggested stack
  are not used (Postgres + local files cover the MVP; see the spec's "local filesystem is
  acceptable" note).
- Browser tests need the full stack and are not part of CI.
- Benchmarks are from one laptop ([docs/benchmark.md](docs/benchmark.md)).

## Tool versions

Python 3.12 · FastAPI 0.150 · SQLAlchemy 2.1 · Alembic 1.20 · Prefect 3.9 · dbt-core 1.12 /
dbt-postgres 1.11 · PostgreSQL 16 · Metabase 0.56.9 · Next.js 16.4 · React 19.3 ·
Tailwind 4.3 · Recharts 3.11 · Playwright 1.65 · Node 22 (Docker image). Exact Python pins:
`pyproject.toml`; web: `frontend/package-lock.json`.

## Project layout

```
src/commercelake/
  api/         FastAPI app: main.py, deps.py (roles, databases), schemas.py, routers/
  core/        settings, DB, models, datasets, sources, security helpers
  connectors/  CSV and API connectors (one shared interface)
  validation/  rules (contracts per dataset) + the engine that applies them
  pipelines/   ingest, validate, transform (dbt), run (the whole pipeline) + Prefect flows
  analytics/   sales + customer metrics (one definition for dashboards and exports)
  bi/          Metabase provisioning
  benchmark.py timing of load, build and dashboard queries
  mock_api/    the fake shop API
  generator/   creates the synthetic shop data
  cli.py       command line tool
frontend/      Next.js web app (+ e2e/ Playwright tests)
docs/          architecture, ERD, dictionary, metrics, API, demo, benchmark, screenshots
migrations/    Alembic database migrations
dbt/           dbt project: staging + warehouse models, macros, tests
data/
  source/      generated "source system" files (not in Git)
  raw/         landed source files (not in Git)
infra/postgres/init/   database setup, runs on first start
tests/
```

## Useful commands

Run `make help`. Most used: `make up`, `make down`, `make reset` (deletes all data),
`make logs`, `make psql`, `make test`.

## Local development without Docker (optional)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
make test
```
