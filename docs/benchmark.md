# Benchmark methodology

`make benchmark` (or `python -m commercelake.benchmark --orders 20000 --runs 10`).

## Method

1. **Isolated database.** The script creates `<db>_bench` on the same Postgres server,
   migrates it to the latest version and empties it. Your real data is never touched.
2. **Reproducible data.** The synthetic generator (fixed seed) writes the CSV files:
   `--orders N`, with N/2 customers and N/4 products, plus ~2% bad rows on purpose
   (so validation and quarantine do real work).
3. **Timed steps.** Each is measured with a monotonic clock (`time.perf_counter`):

   | Step | What it includes |
   |---|---|
   | Historical load + validation | read CSV → raw insert (one transaction per dataset) → validation + quarantine → checkpoint, for all 7 datasets |
   | Warehouse build | `dbt build`: every staging/warehouse/mart model and every test, then the atomic schema swap |
   | Incremental load, no changes | the cost of re-reading only the checkpoint boundary (proves no full re-extract) |
   | Dashboard queries | the exact functions behind the Sales and Customers pages, default filters, repeated `--runs` times; median (p50) and p95 |

4. **Cold vs warm.** The first query run warms the Postgres cache; p50 is the typical
   (warm) number, p95 shows the slow tail.

## Results (Apple M1 Pro, 16 GB, Postgres 16 in Docker, 2026-11-23)

| Data size | Load + validation | Warehouse build (19 models, 65 tests) | Incremental, no changes | Sales query p50 / p95 | Customers query p50 / p95 |
|---|---|---|---|---|---|
| 4,000 orders (29,923 raw rows) | 2.6 s (11,750 rows/s) | 6.0 s | 0.45 s | 7 / 9 ms | 18 / 23 ms |
| 20,000 orders (~150,000 raw rows) | 10.8 s (13,900 rows/s) | 5.5 s | 0.94 s | 20 / 21 ms | 54 / 56 ms |

## What the numbers say

- **Ingestion scales linearly** (≈14k rows/s, batches of 1,000 rows).
- **The warehouse build is dominated by dbt's fixed start-up cost** (~5 s), not data size.
- **Incremental runs avoid full extraction:** < 1 s when nothing changed, at any size.
- **Dashboards stay interactive** (< 60 ms) because they read pre-aggregated marts,
  not raw JSON.

Limits of this benchmark: one machine, one run per size, local Docker disk. Numbers
are for comparison between versions, not a capacity guarantee.
