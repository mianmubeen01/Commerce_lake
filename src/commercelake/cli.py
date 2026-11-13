"""Command line tool:  python -m commercelake.cli <command>

  sources add NAME --type csv --config '{"path": "data/source/csv"}'
  sources list
  sources test NAME
  ingest SOURCE [--dataset orders --dataset customers] [--no-prefect]
  runs [--limit 20]

The API endpoints (Day 5) will call the same functions as this CLI.
"""

from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from commercelake.core.datasets import DATASETS
from commercelake.core.db import get_engine
from commercelake.core.models import PipelineRun, Source
from commercelake.core.sources import SourceError, list_sources, register_source, test_source


def _table(rows: list[list], headers: list[str]) -> None:
    rows = [[("" if v is None else str(v)) for v in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h)
              for i, h in enumerate(headers)]
    print("  ".join(h.ljust(w) for h, w in zip(headers, widths, strict=True)))
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print("  ".join(v.ljust(w) for v, w in zip(r, widths, strict=True)))


def cmd_sources_add(args) -> int:
    try:
        config = json.loads(args.config)
    except json.JSONDecodeError as exc:
        print(f"--config is not valid JSON: {exc}", file=sys.stderr)
        return 2
    with Session(get_engine()) as session:
        source = register_source(session, args.name, args.type, config)
        print(f"Registered source '{source.name}' ({source.source_type}). "
              f"Next: python -m commercelake.cli sources test {source.name}")
    return 0


def cmd_sources_list(args) -> int:
    with Session(get_engine()) as session:
        _table([[s.name, s.source_type, s.status, s.last_test_ok,
                 s.last_tested_at and s.last_tested_at.strftime("%Y-%m-%d %H:%M"),
                 s.last_test_message] for s in list_sources(session)],
               ["NAME", "TYPE", "STATUS", "TEST_OK", "TESTED_AT", "MESSAGE"])
    return 0


def cmd_sources_test(args) -> int:
    with Session(get_engine()) as session:
        result = test_source(session, args.name)
    print(("OK  " if result.ok else "FAIL") + f"  {result.message}")
    return 0 if result.ok else 1


def cmd_ingest(args) -> int:
    from commercelake.pipelines.ingest import IngestionFailed, run_ingestion

    datasets = args.dataset or list(DATASETS)
    if args.no_prefect:
        failed = 0
        for d in datasets:
            try:
                s = run_ingestion(args.source, d)
                print(f"OK    {d:<12} run={s.run_id:<4} rows={s.rows_stored:<6} "
                      f"{s.duration_seconds}s")
            except IngestionFailed as exc:
                failed += 1
                print(f"FAIL  {d:<12} run={exc.summary.run_id:<4} {exc.summary.error}")
        return 1 if failed else 0

    # Imported here: Prefect is slow to import and only needed for this command.
    from commercelake.pipelines.flows import ingest_source_flow
    try:
        ingest_source_flow(args.source, datasets)
    except RuntimeError as exc:
        print(f"FAIL  {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_runs(args) -> int:
    with Session(get_engine()) as session:
        rows = session.execute(
            select(PipelineRun, Source.name).join(Source)
            .order_by(PipelineRun.id.desc()).limit(args.limit)
        ).all()
        _table([[r.id, name, r.dataset, r.mode, r.status, r.rows_read, r.rows_stored,
                 r.started_at.strftime("%Y-%m-%d %H:%M:%S"),
                 r.finished_at and f"{(r.finished_at - r.started_at).total_seconds():.1f}s",
                 r.error_message] for r, name in rows],
               ["RUN", "SOURCE", "DATASET", "MODE", "STATUS", "READ", "STORED",
                "STARTED", "TOOK", "ERROR"])
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="commercelake", description="CommerceLake command line")
    sub = p.add_subparsers(dest="command", required=True)

    src = sub.add_parser("sources", help="register, list and test data sources")
    src_sub = src.add_subparsers(dest="action", required=True)
    add = src_sub.add_parser("add", help="register a source (UC-01)")
    add.add_argument("name")
    add.add_argument("--type", required=True, choices=["csv", "api"])
    add.add_argument("--config", required=True, help="JSON settings for the source type")
    add.set_defaults(func=cmd_sources_add)
    src_sub.add_parser("list", help="list sources").set_defaults(func=cmd_sources_list)
    test = src_sub.add_parser("test", help="test the connection (UC-02)")
    test.add_argument("name")
    test.set_defaults(func=cmd_sources_test)

    ing = sub.add_parser("ingest", help="historical ingestion into the raw layer (UC-04)")
    ing.add_argument("source")
    ing.add_argument("--dataset", action="append", choices=list(DATASETS),
                     help="repeat for several; default: all datasets")
    ing.add_argument("--no-prefect", action="store_true",
                     help="run without Prefect (no Prefect server needed)")
    ing.set_defaults(func=cmd_ingest)

    runs = sub.add_parser("runs", help="show recent pipeline runs (UC-09)")
    runs.add_argument("--limit", type=int, default=20)
    runs.set_defaults(func=cmd_runs)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except SourceError as exc:  
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
