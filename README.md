# CommerceLake

An e-commerce data engineering platform (portfolio project). It brings in shop data
(orders, customers, products, payments), checks and cleans it, stores it in a
warehouse, and shows it on dashboards.

> Status: **Step 2 – synthetic data.** Stack, health check and data generator are done.

## What runs

| Service | URL | What it does |
|---|---|---|
| API (FastAPI) | http://localhost:8000/docs | Our backend |
| Prefect | http://localhost:4200 | Runs and records pipelines |
| Metabase | http://localhost:3000 | Business dashboards |
| PostgreSQL | localhost:5432 | Metadata + all data layers |

## Quick start

Needs: Docker (with Compose), Make.

```bash
cp .env.example .env      # then change POSTGRES_PASSWORD
make up                   # build and start everything
make health               # -> {"status":"ok","database":"ok"}
make data                 # create the fake shop data
```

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
| order_items | order_item_id, order_id, product_id, quantity, unit_price |
| payments | payment_id, order_id, amount, method, status, payment_date |
| refunds | refund_id, order_id, refund_amount, reason, status, refund_date |
| inventory | product_id, available_quantity, snapshot_date |

All tables except inventory also have `updated_at` (used for incremental loading).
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

## Project layout

```
src/commercelake/
  api/         FastAPI app
  core/        settings, database connection
  pipelines/   Prefect flows (ingest, validate, load)
  generator/   creates the synthetic shop data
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
