# CommerceLake

An e-commerce data engineering platform (portfolio project). It brings in shop data
(orders, customers, products, payments), checks and cleans it, stores it in a
warehouse, and shows it on dashboards.

> Status: **Day 1 – foundation.** Only the stack and a health check exist so far.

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

## Project layout

```
src/commercelake/
  api/         FastAPI app
  core/        settings, database connection
  pipelines/   Prefect flows (ingest, validate, load)
dbt/           SQL transformations (staging + warehouse)
data/
  generator/   script that creates synthetic data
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
