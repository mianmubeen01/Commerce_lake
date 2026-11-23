"""Command line tool:  python -m commercelake.cli <command>

  sources add NAME --type csv --config '{"path": "data/source/csv"}'
  sources list
  sources test NAME
  ingest SOURCE [--incremental] [--transform] [--dataset orders ...] [--no-prefect]
                [--skip-validation]
  validate SOURCE [--dataset orders ...] [--run RUN_ID]
  transform [--no-prefect] [--verbose]
  transforms [--limit 10]
  retry RUN_ID
  runs [--limit 20]
  checkpoints
  freshness [--max-age-hours 24]
  quality [--limit 20] | quality --run VALIDATION_RUN_ID
  quarantine [--dataset orders] [--limit 20]
  schedule SOURCE [--every-minutes 60]       (default: the source's schedule)
  sources configure NAME [--dataset orders ...] [--mode incremental] [--schedule-minutes 60]
  reprocess SOURCE [--dataset orders ...] [--no-transform]
  alerts [--open] | check-freshness [--max-age-hours 24]
  recover-runs [--older-than-minutes 60]
  create-admin --email EMAIL --name NAME     (asks for the password)
  demo-users                                 (local demos only)
  users

The API (api/routers/) calls the same functions as this CLI.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from commercelake.core.auth import UserError, create_user
from commercelake.core.datasets import DATASETS
from commercelake.core.db import get_engine
from commercelake.core.models import (
    Checkpoint,
    PipelineRun,
    QualityResult,
    QuarantineRecord,
    Source,
    TransformRun,
    User,
    ValidationRun,
)
from commercelake.core.sources import (
    SourceError,
    configure_ingestion,
    datasets_of,
    list_sources,
    register_source,
    test_source,
)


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
                 "all" if not s.datasets else ",".join(s.datasets), s.ingest_mode,
                 s.schedule_minutes and f"{s.schedule_minutes} min",
                 s.last_test_message] for s in list_sources(session)],
               ["NAME", "TYPE", "STATUS", "TEST_OK", "TESTED_AT", "DATASETS", "MODE",
                "SCHEDULE", "MESSAGE"])
    return 0


def cmd_sources_configure(args) -> int:
    with Session(get_engine()) as session:
        s = configure_ingestion(session, args.name, datasets=args.dataset, mode=args.mode,
                                schedule_minutes=args.schedule_minutes)
        print(f"OK  {s.name}: datasets={','.join(datasets_of(s))} mode={s.ingest_mode} "
              f"schedule={f'every {s.schedule_minutes} min' if s.schedule_minutes else 'off'}")
    return 0


def cmd_sources_test(args) -> int:
    with Session(get_engine()) as session:
        result = test_source(session, args.name)
    print(("OK  " if result.ok else "FAIL") + f"  {result.message}")
    return 0 if result.ok else 1


def _print_result(r) -> None:
    i, v = r.ingest, r.validation
    line = f"{'OK  ' if r.ok else 'FAIL'}  {r.dataset:<12}"
    if i:
        line += f" {i.mode} run={i.run_id:<4} rows={i.rows_stored:<6}"
    if v:
        line += f" valid={v.rows_valid:<6} quarantined={v.rows_quarantined:<4}"
        line += f" checkpoint={v.checkpoint or '-'}"
    if r.problem:
        line += f" {r.problem}"
    print(line)


def _print_transform(summary, problem) -> None:
    if summary is None:
        print(f"SKIP  transform    {problem}")
        return
    print(f"{'OK  ' if summary.status == 'success' else 'FAIL'}  transform    "
          f"run={summary.transform_run_id:<4} models={summary.models_built:<3} "
          f"tests passed={summary.tests_passed} failed={summary.tests_failed} "
          f"in {summary.duration_seconds}s" + (f" {problem}" if problem else ""))


def cmd_ingest(args) -> int:
    # Not given = the datasets the source is configured for (sources configure).
    datasets = [d for d in DATASETS if d in set(args.dataset)] if args.dataset else None
    validate = not args.skip_validation
    mode = "incremental" if args.incremental else "historical"
    if args.transform and not validate:
        print("--transform needs validation (only validated data reaches the warehouse)",
              file=sys.stderr)
        return 2
    if args.no_prefect:
        from commercelake.pipelines.run import run_pipeline

        result = run_pipeline(args.source, mode, datasets, validate, args.transform)
        for r in result.datasets:
            _print_result(r)
        if args.transform:
            _print_transform(result.transform, result.transform_problem)
        return 0 if result.ok else 1

    # Imported here: Prefect is slow to import and only needed for this command.
    from commercelake.pipelines.flows import ingest_source_flow
    try:
        ingest_source_flow(args.source, datasets, mode=mode, with_validation=validate,
                           with_transform=args.transform)
    except RuntimeError as exc:
        print(f"FAIL  {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_transform(args) -> int:
    if args.no_prefect:
        from commercelake.pipelines.transform import TransformFailed, run_transform

        try:
            _print_transform(run_transform(verbose=args.verbose), None)
        except TransformFailed as exc:
            _print_transform(exc.summary, exc.summary.error)
            return 1
        return 0

    from commercelake.pipelines.flows import transform_flow
    try:
        transform_flow(verbose=args.verbose)
    except RuntimeError as exc:
        print(f"FAIL  {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_transforms(args) -> int:
    with Session(get_engine()) as session:
        rows = session.scalars(select(TransformRun).order_by(TransformRun.id.desc())
                               .limit(args.limit)).all()
        _table([[t.id, t.status, t.models_built, t.tests_passed, t.tests_failed, t.warnings,
                 t.started_at.strftime("%Y-%m-%d %H:%M:%S"),
                 t.finished_at and f"{(t.finished_at - t.started_at).total_seconds():.1f}s",
                 t.error_message] for t in rows],
               ["RUN", "STATUS", "MODELS", "TESTS_OK", "TESTS_FAILED", "WARN", "STARTED",
                "TOOK", "ERROR"])
    return 0


def cmd_validate(args) -> int:
    """Re-validate the latest (or a given) ingestion run, e.g. after changing a rule."""
    from commercelake.pipelines.validate import ValidationFailed, run_validation

    if args.run and len(args.dataset or []) != 1:
        print("--run needs exactly one --dataset", file=sys.stderr)
        return 2
    failed = 0
    for d in [d for d in DATASETS if d in set(args.dataset or DATASETS)]:
        try:
            s = run_validation(args.source, d, args.run)
            print(f"OK    {d:<12} validation={s.validation_run_id:<4} "
                  f"ingest run={s.ingest_run_id:<4} valid={s.rows_valid:<6} "
                  f"quarantined={s.rows_quarantined}")
        except ValidationFailed as exc:
            failed += 1
            s = exc.summary
            print(f"FAIL  {d:<12} validation={s.validation_run_id:<4} {s.error}")
    return 1 if failed else 0


def cmd_retry(args) -> int:
    from commercelake.pipelines.run import retry_run

    result = retry_run(args.run_id, with_transform=args.transform)
    print(f"Retrying run {args.run_id}:")
    _print_result(result)
    if args.transform:
        _print_transform(result.transform, result.transform_problem)
    return 0 if result.ok and not result.transform_problem else 1


def cmd_reprocess(args) -> int:
    from commercelake.pipelines.run import reprocess

    result = reprocess(args.source, args.dataset, with_transform=not args.no_transform)
    for v in result.validations:
        print(f"{'OK  ' if v.status == 'success' else 'FAIL'}  {v.dataset:<12} "
              f"ingest run={v.ingest_run_id:<4} valid={v.rows_valid:<6} "
              f"quarantined={v.rows_quarantined}")
    if not result.validations:
        print("Nothing to re-validate: no run has quarantined records.")
    for p in result.problems:
        print(f"FAIL  {p}")
    if not args.no_transform:
        _print_transform(result.transform, result.transform_problem)
    return 0 if result.ok else 1


def cmd_alerts(args) -> int:
    from commercelake.core.models import Alert

    with Session(get_engine()) as session:
        query = select(Alert).order_by(Alert.id.desc()).limit(args.limit)
        if args.open:
            query = query.where(Alert.acknowledged_at.is_(None))
        _table([[a.id, a.at.strftime("%Y-%m-%d %H:%M"), a.severity, a.kind,
                 f"{a.source or ''}{'.' + a.dataset if a.dataset else ''}",
                 "yes" if a.delivered else "NO", "open" if a.acknowledged_at is None else "ack",
                 a.message] for a in session.scalars(query)],
               ["ID", "AT", "SEVERITY", "KIND", "WHAT", "SENT", "STATE", "MESSAGE"])
    return 0


def cmd_check_freshness(args) -> int:
    from datetime import timedelta

    from commercelake.core.alerts import check_freshness

    raised = check_freshness(get_engine(), max_age=timedelta(hours=args.max_age_hours))
    print(f"{len(raised)} new stale-data alert(s)" + (f": ids {raised}" if raised else ""))
    return 0


def cmd_recover_runs(args) -> int:
    from datetime import timedelta

    from commercelake.pipelines.run import recover_interrupted_runs

    counts = recover_interrupted_runs(older_than=timedelta(minutes=args.older_than_minutes))
    print(f"Marked as failed (interrupted): {counts}")
    return 0


def cmd_runs(args) -> int:
    with Session(get_engine()) as session:
        rows = session.execute(
            select(PipelineRun, Source.name).join(Source)
            .order_by(PipelineRun.id.desc()).limit(args.limit)
        ).all()
        _table([[r.id, name, r.dataset, r.mode, r.status, r.attempt, r.retry_of_run_id,
                 r.cursor_from, r.rows_read, r.rows_stored,
                 r.started_at.strftime("%Y-%m-%d %H:%M:%S"),
                 r.finished_at and f"{(r.finished_at - r.started_at).total_seconds():.1f}s",
                 r.error_message] for r, name in rows],
               ["RUN", "SOURCE", "DATASET", "MODE", "STATUS", "TRY", "RETRY_OF", "SINCE",
                "READ", "STORED", "STARTED", "TOOK", "ERROR"])
    return 0


def cmd_checkpoints(args) -> int:
    with Session(get_engine()) as session:
        rows = session.execute(select(Checkpoint, Source.name).join(Source)
                               .order_by(Source.name, Checkpoint.dataset)).all()
        _table([[name, c.dataset, c.cursor_value, c.run_id,
                 c.updated_at.strftime("%Y-%m-%d %H:%M:%S")] for c, name in rows],
               ["SOURCE", "DATASET", "CHECKPOINT", "SET_BY_RUN", "UPDATED_AT"])
    return 0


def cmd_freshness(args) -> int:
    from datetime import timedelta

    from commercelake.pipelines.monitor import freshness

    rows = freshness(max_age=timedelta(hours=args.max_age_hours))
    _table([[f.source, f.dataset, f.status.upper() if f.status != "fresh" else f.status,
             f.last_good_at and f.last_good_at.strftime("%Y-%m-%d %H:%M"),
             f.age and f"{f.age.total_seconds() / 3600:.1f}h", f.checkpoint] for f in rows],
           ["SOURCE", "DATASET", "STATUS", "LAST_GOOD_LOAD", "AGE", "CHECKPOINT"])
    return 1 if any(f.status == "stale" for f in rows) else 0


def cmd_schedule(args) -> int:
    from commercelake.core.sources import get_source
    from commercelake.pipelines.flows import serve_incremental

    every = args.every_minutes
    if every is None:   # the schedule saved on the source (sources configure)
        with Session(get_engine()) as session:
            every = get_source(session, args.source).schedule_minutes or 60
    print(f"Incremental loads for '{args.source}' every {every} min. "
          "See them in the Prefect UI. Ctrl+C to stop.")
    serve_incremental(args.source, every)
    return 0


def cmd_quality(args) -> int:
    with Session(get_engine()) as session:
        if args.run:
            rows = session.scalars(select(QualityResult)
                                   .where(QualityResult.validation_run_id == args.run)
                                   .order_by(QualityResult.failed.desc(), QualityResult.field))
            _table([[q.field, q.rule, q.checked, q.checked - q.failed, q.failed,
                     f"{(q.checked - q.failed) / q.checked:.1%}" if q.checked else "-"]
                    for q in rows], ["FIELD", "RULE", "CHECKED", "PASSED", "FAILED", "PASS_RATE"])
            return 0
        rows = session.execute(
            select(ValidationRun, Source.name).join(Source)
            .order_by(ValidationRun.id.desc()).limit(args.limit)).all()
        _table([[v.id, name, v.dataset, v.ingest_run_id, v.status, v.rows_checked,
                 v.rows_valid, v.rows_quarantined,
                 f"{v.rows_quarantined / v.rows_checked:.1%}" if v.rows_checked else "-",
                 v.error_message] for v, name in rows],
               ["VALIDATION", "SOURCE", "DATASET", "INGEST_RUN", "STATUS", "CHECKED",
                "VALID", "QUARANTINED", "BAD_RATE", "ERROR"])
    print("\nDetails per rule: python -m commercelake.cli quality --run VALIDATION_ID")
    return 0


def cmd_quarantine(args) -> int:
    with Session(get_engine()) as session:
        query = select(QuarantineRecord).order_by(QuarantineRecord.id.desc()).limit(args.limit)
        if args.dataset:
            query = query.where(QuarantineRecord.dataset == args.dataset)
        rows = session.scalars(query).all()
        _table([[q.dataset, q.record_key, f"{q.source_location}:{q.source_position}",
                 "; ".join(f"{i['field']} {i['message']}"
                           + (f" ({i['value']})" if i.get("value") else "") for i in q.issues)]
                for q in rows], ["DATASET", "KEY", "WHERE", "ISSUES"])
    return 0


def cmd_create_admin(args) -> int:
    """The first admin (or a rescue admin). Needs shell access to the server, which
    is the point: nobody can become admin through the API without an admin."""
    password = os.environ.get("ADMIN_PASSWORD")
    if not password:
        password = getpass.getpass("Password (12+ characters): ")
        if password != getpass.getpass("Same password again: "):
            print("Error: the passwords are different", file=sys.stderr)
            return 1
    with Session(get_engine()) as session:
        user = create_user(session, email=args.email, full_name=args.name, role="admin",
                           password=password, must_change_password=False)
        print(f"OK  admin {user.email} created (id {user.id})")
    return 0


DEMO_PASSWORD = "Demo-Password-2026!"


def cmd_demo_users(args) -> int:
    """One user per role for local demos and browser tests. Refuses outside APP_ENV=local:
    a known password must never exist on a real deployment."""
    from commercelake.core.config import get_settings

    if get_settings().app_env != "local":
        print("Refused: demo users are only for APP_ENV=local", file=sys.stderr)
        return 1
    with Session(get_engine()) as session:
        for role in ("admin", "operator", "viewer"):
            email = f"demo.{role}@example.com"
            if session.scalar(select(User).where(User.email == email)):
                print(f"OK  {email} exists")
                continue
            create_user(session, email=email, full_name=f"Demo {role.title()}", role=role,
                        password=DEMO_PASSWORD, must_change_password=False)
            print(f"OK  {email} created ({role}), password {DEMO_PASSWORD}")
    return 0


def cmd_users(args) -> int:
    with Session(get_engine()) as session:
        _table([[u.id, u.email, u.full_name, u.role, u.is_active, u.must_change_password,
                 u.last_login_at and u.last_login_at.strftime("%Y-%m-%d %H:%M")]
                for u in session.scalars(select(User).order_by(User.id))],
               ["ID", "EMAIL", "NAME", "ROLE", "ACTIVE", "MUST_CHANGE_PW", "LAST_LOGIN"])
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
    cfg = src_sub.add_parser("configure", help="datasets, mode and schedule (UC-03)")
    cfg.add_argument("name")
    cfg.add_argument("--dataset", action="append", choices=list(DATASETS),
                     help="repeat for several; default: all datasets")
    cfg.add_argument("--mode", choices=["historical", "incremental"], default="incremental")
    cfg.add_argument("--schedule-minutes", type=int, help="omit for no schedule")
    cfg.set_defaults(func=cmd_sources_configure)

    ing = sub.add_parser("ingest", help="ingest into raw + validate (UC-04 / UC-05)")
    ing.add_argument("source")
    ing.add_argument("--incremental", action="store_true",
                     help="only records changed since the checkpoint (default: historical)")
    ing.add_argument("--dataset", action="append", choices=list(DATASETS),
                     help="repeat for several; default: all datasets")
    ing.add_argument("--no-prefect", action="store_true",
                     help="run without Prefect (no Prefect server needed)")
    ing.add_argument("--skip-validation", action="store_true",
                     help="only load into raw; validate later with the validate command")
    ing.add_argument("--transform", action="store_true",
                     help="then rebuild the warehouse with dbt (only if every dataset succeeded)")
    ing.set_defaults(func=cmd_ingest)

    trf = sub.add_parser("transform", help="rebuild staging + warehouse with dbt (UC-08)")
    trf.add_argument("--no-prefect", action="store_true")
    trf.add_argument("--verbose", action="store_true", help="show every model and test")
    trf.set_defaults(func=cmd_transform)

    trs = sub.add_parser("transforms", help="show recent transform (dbt) runs")
    trs.add_argument("--limit", type=int, default=10)
    trs.set_defaults(func=cmd_transforms)

    val = sub.add_parser("validate", help="validate ingested data (UC-05)")
    val.add_argument("source")
    val.add_argument("--dataset", action="append", choices=list(DATASETS))
    val.add_argument("--run", type=int, help="a specific ingestion run id")
    val.set_defaults(func=cmd_validate)

    rty = sub.add_parser("retry", help="retry a failed ingestion run (UC-10)")
    rty.add_argument("run_id", type=int)
    rty.add_argument("--transform", action="store_true",
                     help="then rebuild the warehouse (if every dataset is in a good state)")
    rty.set_defaults(func=cmd_retry)

    rep = sub.add_parser("reprocess", help="re-validate quarantined runs + rebuild (Workflow D)")
    rep.add_argument("source")
    rep.add_argument("--dataset", action="append", choices=list(DATASETS))
    rep.add_argument("--no-transform", action="store_true")
    rep.set_defaults(func=cmd_reprocess)

    alr = sub.add_parser("alerts", help="alert events (failed runs, stale data)")
    alr.add_argument("--open", action="store_true", help="only unacknowledged alerts")
    alr.add_argument("--limit", type=int, default=20)
    alr.set_defaults(func=cmd_alerts)

    chk = sub.add_parser("check-freshness", help="raise stale-data alerts now")
    chk.add_argument("--max-age-hours", type=float, default=24)
    chk.set_defaults(func=cmd_check_freshness)

    rec = sub.add_parser("recover-runs", help="mark runs stuck in 'running' as failed")
    rec.add_argument("--older-than-minutes", type=int, default=60)
    rec.set_defaults(func=cmd_recover_runs)

    runs = sub.add_parser("runs", help="show recent pipeline runs (UC-09)")
    runs.add_argument("--limit", type=int, default=20)
    runs.set_defaults(func=cmd_runs)

    sub.add_parser("checkpoints", help="incremental checkpoints per dataset").set_defaults(
        func=cmd_checkpoints)

    fresh = sub.add_parser("freshness", help="age of the newest good data per dataset")
    fresh.add_argument("--max-age-hours", type=float, default=24)
    fresh.set_defaults(func=cmd_freshness)

    qual = sub.add_parser("quality", help="data quality results (UC-06)")
    qual.add_argument("--limit", type=int, default=20)
    qual.add_argument("--run", type=int, help="validation run id: show every rule")
    qual.set_defaults(func=cmd_quality)

    quar = sub.add_parser("quarantine", help="records that failed validation")
    quar.add_argument("--dataset", choices=list(DATASETS))
    quar.add_argument("--limit", type=int, default=20)
    quar.set_defaults(func=cmd_quarantine)

    sch = sub.add_parser("schedule", help="run incremental loads on a timer (Prefect)")
    sch.add_argument("source")
    sch.add_argument("--every-minutes", type=int, default=None,
                     help="default: the source's saved schedule, else 60")
    sch.set_defaults(func=cmd_schedule)

    adm = sub.add_parser("create-admin", help="create an admin user (asks for the password)")
    adm.add_argument("--email", required=True)
    adm.add_argument("--name", required=True)
    adm.set_defaults(func=cmd_create_admin)

    sub.add_parser("demo-users", help="demo admin/operator/viewer (APP_ENV=local only)"
                   ).set_defaults(func=cmd_demo_users)

    usr = sub.add_parser("users", help="list users and their roles")
    usr.set_defaults(func=cmd_users)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (SourceError, UserError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
