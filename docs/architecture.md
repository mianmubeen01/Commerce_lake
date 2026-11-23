# Architecture

```mermaid
flowchart LR
  subgraph Sources["External data sources"]
    CSV[(CSV folder)]
    API[Mock shop REST API]
  end

  subgraph Platform["CommerceLake (Docker Compose)"]
    direction LR
    ING["Ingestion<br/>connectors → raw<br/>(one transaction per run)"]
    VAL["Validation<br/>rules → valid / quarantine<br/>checkpoint moves on success"]
    DBT["dbt build<br/>staging → warehouse → marts<br/>65 tests, atomic swap"]
    PG[("PostgreSQL<br/>meta · raw · quarantine<br/>staging · warehouse")]
    LAND[/"data/raw landing files"/]
    ALR["Alerts<br/>meta.alerts → log / webhook"]
    PRE["Prefect<br/>scheduler + flow history"]
    FAST["FastAPI<br/>auth · roles · REST"]
  end

  subgraph Users["Users"]
    WEB["Web app (Next.js)<br/>dashboards · explorer · ops"]
    MB["Metabase<br/>BI dashboards"]
  end

  CSV --> ING
  API --> ING
  ING --> PG
  ING --> LAND
  PG --> VAL --> PG
  PG --> DBT --> PG
  PRE -->|incremental on a timer| ING
  ING -. failure .-> ALR
  VAL -. failure .-> ALR
  DBT -. failure .-> ALR
  PRE -. stale data .-> ALR
  FAST <--> PG
  WEB <-->|JWT + refresh cookie| FAST
  MB -->|read-only role| PG
```

## Components

| Component | Code | Role |
|---|---|---|
| Connectors | `src/commercelake/connectors/` | One interface (`test_connection`, `list_datasets`, `extract`) for CSV and API sources |
| Ingestion | `pipelines/ingest.py` | Source → `raw.<dataset>` (payload as received + key + hash), all-or-nothing |
| Validation | `validation/`, `pipelines/validate.py` | Contracts per dataset; bad records → `quarantine.records`; checkpoint advances in the same transaction |
| Orchestration | `pipelines/run.py`, `pipelines/flows.py` | Parents-first loads, retry, reprocess, Prefect flows + scheduler |
| Transformation | `dbt/` | Staging (valid, latest version, typed) → star schema → marts |
| Alerts | `core/alerts.py` | Record every alert, then deliver to the channel (log or webhook) |
| API | `api/` | REST, JWT auth, roles viewer < operator < admin |
| Analytics | `analytics/queries.py` | Every dashboard metric, defined once, used by pages + exports |
| Web app | `frontend/` | Next.js: analytics, explorer, pipelines, quality, sources, monitoring, users |
| BI | `bi/metabase.py` | Provisions Metabase dashboards on the read-only role |

## Key design decisions

- **Raw is append-only and never changed.** Every version is kept, so data can always be
  re-validated and rebuilt (reprocessing).
- **Two transactions per run.** Bookkeeping (`meta.pipeline_runs`) is committed separately
  from data, so a failed run is always visible and never leaves half its rows.
- **Checkpoint moves only after validation succeeds**, only forward, and only from valid
  records. A failed or retried run reads from the same safe point.
- **Warehouse builds are atomic.** dbt builds into `*__build` schemas, which are swapped
  in only when every test passed.
- **Least privilege for reading.** The SQL explorer and Metabase use `commercelake_reader`:
  SELECT on staging + warehouse only, read-only, 5 s timeout.
- **Secrets stay in `.env`.** Sources store env var *names*; error messages and alerts are
  redacted.

## End-to-end flows

| Flow | Path |
|---|---|
| A · Initial load | Sources page → Test → Configure → Run pipeline (historical) → validate → build → Sales dashboard |
| B · Incremental | Scheduler (or Run pipeline) → read `>= checkpoint` → validate → build → checkpoint committed |
| C · Failure recovery | Source down → run `failed` + alert → Monitoring / run drawer → Retry → build |
| D · Data quality | Rule rejects records → quarantine + quality report → fix rule → Reprocess → build |
| E · Finance | Sales dashboard → period filter → gross / refunds / net → Export CSV |
