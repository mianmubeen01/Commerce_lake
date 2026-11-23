"""Benchmark: how fast are ingestion, validation, the warehouse build and the dashboards?

    make benchmark                       (= python -m commercelake.benchmark)
    python -m commercelake.benchmark --orders 20000 --runs 20

Method (docs/benchmark.md): a SEPARATE database "<db>_bench" is created, migrated and
emptied, so real data is never touched. Synthetic data of the chosen size is generated,
then each step is timed with a monotonic clock:
  1. historical load (extract + raw insert + validation) of all 7 datasets
  2. warehouse build (dbt build: every model + every test, atomic swap)
  3. incremental load with NO changes (cost of the checkpoint boundary only)
  4. dashboard queries (sales + customers), repeated --runs times: p50 / p95
"""

from __future__ import annotations

import argparse
import statistics
import tempfile
import time
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from commercelake.analytics import queries as q
from commercelake.core.config import get_settings
from commercelake.core.datasets import DATASETS
from commercelake.core.sources import register_source, test_source
from commercelake.generator.__main__ import main as generate_files
from commercelake.pipelines.run import run_pipeline
from commercelake.pipelines.transform import run_transform


def bench_engine():
    url = make_url(get_settings().database_url)
    bench = url.set(database=f"{url.database}_bench")
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        if not conn.scalar(text("select 1 from pg_database where datname = :n"),
                           {"n": bench.database}):
            conn.execute(text(f'create database "{bench.database}"'))
    admin.dispose()
    cfg = Config("alembic.ini")
    cfg.cmd_opts = argparse.Namespace(x=[f"db_url={bench.render_as_string(False)}"])
    command.upgrade(cfg, "head")
    engine = create_engine(bench)
    raw = ", ".join(f"raw.{d}" for d in DATASETS)
    with engine.begin() as conn:
        conn.execute(text(f"truncate {raw}, quarantine.records, meta.quality_results, "
                          "meta.validation_runs, meta.checkpoints, meta.pipeline_runs, "
                          "meta.sources, meta.transform_runs, meta.alerts "
                          "restart identity cascade"))
    return engine


def timed(fn):
    start = time.perf_counter()
    out = fn()
    return out, time.perf_counter() - start


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="CommerceLake benchmark")
    p.add_argument("--orders", type=int, default=4000)
    p.add_argument("--runs", type=int, default=10, help="repeats per dashboard query")
    args = p.parse_args(argv)
    customers, products = max(args.orders // 2, 50), max(args.orders // 4, 20)

    engine = bench_engine()
    work = Path(tempfile.mkdtemp(prefix="cl-bench-"))
    generate_files(["--out", str(work / "csv"), "--orders", str(args.orders),
                    "--customers", str(customers), "--products", str(products)])
    with Session(engine) as s:
        register_source(s, "bench_csv", "csv", {"path": str(work / "csv")})
        assert test_source(s, "bench_csv").ok

    opts = {"engine": engine, "raw_root": work / "raw"}
    load, t_load = timed(lambda: run_pipeline("bench_csv", "historical", **opts))
    assert load.ok, [r.problem for r in load.datasets if not r.ok]
    rows = sum(r.ingest.rows_stored for r in load.datasets)
    build, t_build = timed(lambda: run_transform(engine=engine))
    inc, t_inc = timed(lambda: run_pipeline("bench_csv", "incremental", **opts))
    assert inc.ok

    query_times = {}
    with engine.connect() as conn:
        conn.execute(text("set search_path = warehouse, staging"))
        f = q.resolve_filters(conn, None, None, None)
        for name, fn in (("sales dashboard", q.sales_dashboard),
                         ("customer dashboard", q.customer_dashboard)):
            samples = [timed(lambda fn=fn: fn(conn, f))[1] * 1000 for _ in range(args.runs)]
            query_times[name] = (statistics.median(samples),
                                 sorted(samples)[max(0, int(len(samples) * 0.95) - 1)])

    print(f"\n## CommerceLake benchmark: {args.orders:,} orders, {rows:,} raw rows\n")
    print("| Step | Time | Throughput |\n|---|---|---|")
    print(f"| Historical load + validation (7 datasets) | {t_load:.2f} s "
          f"| {rows / t_load:,.0f} rows/s |")
    print(f"| Warehouse build ({build.models_built} models, {build.tests_passed} tests) "
          f"| {t_build:.2f} s | |")
    print(f"| Incremental load, no changes | {t_inc:.2f} s | |")
    for name, (p50, p95) in query_times.items():
        print(f"| {name} query (p50 / p95 of {args.runs}) | {p50:.0f} / {p95:.0f} ms | |")
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
