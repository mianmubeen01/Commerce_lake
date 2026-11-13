# CommerceLake

An e-commerce data engineering platform (portfolio project). It brings in shop data
(orders, customers, products, payments), checks and cleans it, stores it in a
warehouse, and shows it on dashboards.

> Status: **Step 3 – ingestion.** Sources can be registered and tested, and all datasets
> can be loaded from CSV or the mock API into the raw layer, with every run recorded.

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
make ingest               # load all datasets from CSV into raw (via Prefect)
make ingest SOURCE=shop_api
make runs                 # see what happened
```

**Upgrading an existing `.env`:** copy the new `SHOP_API_KEY` / `MOCK_API_*` lines from
`.env.example` into your `.env`.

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
ingest SOURCE [--dataset orders ...] [--no-prefect]
runs [--limit 20]
```

**Try a failure:** turn the mock API "off", ingest, turn it on, ingest again:

```bash
curl -X POST -H "X-API-Key: $SHOP_API_KEY" "localhost:8001/_admin/outage?down=true"
docker compose exec api python -m commercelake.cli ingest shop_api --dataset orders
curl -X POST -H "X-API-Key: $SHOP_API_KEY" "localhost:8001/_admin/outage?down=false"
docker compose exec api python -m commercelake.cli ingest shop_api --dataset orders
make runs
```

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
  pipelines/   ingestion logic + Prefect flows
  mock_api/    the fake shop API
  generator/   creates the synthetic shop data
  cli.py       command line tool
migrations/    Alembic database migrations
dbt/           SQL transformations (staging + warehouse)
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
