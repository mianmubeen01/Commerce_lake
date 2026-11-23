# Demo script (≈ 8 minutes)

The recorded version: [demo/commercelake-demo.webm](demo/commercelake-demo.webm)
(regenerate: `make demo-video`). Spec §18 flow:
**Register Source → Ingest → Validate → Transform → Load Warehouse → View Analytics →
Monitor Pipeline → Recover from Failure.**

## Before the demo

```bash
make up && make data && make sources && make ingest && make transform
make demo-users          # demo.admin / demo.operator / demo.viewer @example.com
make metabase            # optional: Metabase dashboards
```

Open http://localhost:3001 and sign in as `demo.admin@example.com` / `Demo-Password-2026!`.

## Steps

| # | Show | Say |
|---|---|---|
| 1 | Overview | Revenue from the warehouse + platform health in one place |
| 2 | Sources → Test connection | Secrets live in `.env`; the source stores only the variable name. A test reads no data. |
| 3 | Sources → Configure ingestion | Pick datasets (parents are added automatically), default mode, schedule |
| 4 | Pipelines → Run pipeline (incremental) | Each dataset: one transaction into raw, then validation, then the checkpoint |
| 5 | Pipelines → Warehouse builds | dbt: 19 models, 65 tests; swapped in only if all pass |
| 6 | Click a run | The steps, counts, validation and checkpoint of one run |
| 7 | Data quality | Rules with failures and each quarantined record with its reason |
| 8 | Sales → change period + segment → Export CSV | KPIs vs prior period; the CSV carries the same filters |
| 9 | Customers | New vs returning, repeat rate, cohort heatmap (month 0 = 100%) |
| 10 | Dataset explorer → run a query, then `drop table fact_orders` | Read-only database role: writes are refused |
| 11 | **Failure:** `curl -X POST -H "X-API-Key: $SHOP_API_KEY" "localhost:8001/_admin/outage?down=true"`, then run the pipeline for `shop_api` | Run fails, nothing half-written, checkpoint unchanged, alert raised |
| 12 | Monitoring | The alert; freshness; checkpoints |
| 13 | Turn the API back on (`down=false`), open the failed run → **Retry** | Retry reads from the same checkpoint, then rebuilds: no lost or duplicate records |
| 14 | Users & access (admin) → change a role | Takes effect on the next request; recorded in the audit log |
| 15 | Metabase (optional) http://localhost:3000 | Same numbers in the BI tool, on the read-only role |
