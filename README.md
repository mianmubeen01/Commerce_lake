# CommerceLake

An e-commerce data engineering platform (portfolio project). It brings in shop data
(orders, customers, products, payments), checks and cleans it, stores it in a
warehouse, and shows it on dashboards.

> Status: **Step 6 – warehouse.** Data is loaded, validated and turned by dbt into clean
> staging tables and a star-schema warehouse, tested on every build.

## What runs

| Service | URL | What it does |
|---|---|---|
| API (FastAPI) | http://localhost:8000/docs | Our backend |
| Prefect | http://localhost:4200 | Runs and records pipelines |
| Metabase | http://localhost:3000 | Business dashboards |
| PostgreSQL | localhost:5432 | Metadata + all data layers |
| Mock shop API | http://localhost:8001/docs | Fake "outside" source (needs `X-API-Key`) |

## Quick start

Needs: Docker (with Compose), Make.

```bash
cp .env.example .env      # then change POSTGRES_PASSWORD
make up                   # build and start everything
make health               # -> {"status":"ok","database":"ok"}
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
```

**Upgrading an existing `.env`:** copy any new lines from `.env.example` into your
`.env` (Step 3: `SHOP_API_KEY`, `MOCK_API_*`; Step 5: `MOCK_API_AS_OF`, `SCHEDULE_*`).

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

**Known limitation:** `dbt build` replaces tables one by one. If a dbt test fails halfway,
some warehouse tables are already new and some are old. The failed build is recorded
(`make transforms`). Fix for later: build into a separate schema and swap it in only when
every test passed.

Useful: `make transform` (quiet, one summary line), `docker compose exec api python -m
commercelake.cli transform --verbose` (every model and test), `make dbt ARGS="test --select
fact_orders"` (any dbt command).

## Tests

```bash
pip install -e ".[dev]"
make test         # all tests; database tests use a separate "<db>_test" database
make test-unit    # only tests that need no database
```

Database tests are skipped automatically if Postgres is not running.

## Project layout

```
src/commercelake/
  api/         FastAPI app
  core/        settings, DB, models, datasets, sources, security helpers
  connectors/  CSV and API connectors (one shared interface)
  validation/  rules (contracts per dataset) + the engine that applies them
  pipelines/   ingest, validate, transform (dbt), run (the whole pipeline) + Prefect flows
  mock_api/    the fake shop API
  generator/   creates the synthetic shop data
  cli.py       command line tool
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
