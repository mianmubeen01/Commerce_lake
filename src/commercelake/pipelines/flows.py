"""Prefect flows: thin wrappers around the plain functions in run.py and transform.py.

Prefect adds the UI, logs, scheduling and run history in Prefect's own
database. Our own meta tables stay the source of truth for the app.
"""

from __future__ import annotations

from datetime import timedelta

from prefect import flow, get_run_logger
from prefect.runtime import flow_run

from commercelake.pipelines.run import (
    DatasetResult,
    PipelineResult,
    ingest_and_validate,
    run_pipeline,
)
from commercelake.pipelines.transform import TransformFailed, TransformSummary, run_transform


@flow(name="ingest-dataset")
def ingest_dataset_flow(source_name: str, dataset: str, mode: str = "historical",
                        with_validation: bool = True) -> DatasetResult:
    result = ingest_and_validate(source_name, dataset, mode, with_validation, flow_run.id)
    if not result.ok:
        raise RuntimeError(f"{dataset}: {result.problem}")
    return result


@flow(name="ingest-source")
def ingest_source_flow(source_name: str, datasets: list[str] | None = None,
                       mode: str = "historical", with_validation: bool = True,
                       with_transform: bool = False,
                       check_freshness: bool = False) -> PipelineResult:
    """Ingest (and validate) several datasets parents-first, then optionally dbt.

    One failing dataset does not stop the others, but the flow is marked
    failed at the end if anything had a problem (and the transform is skipped).
    """
    logger = get_run_logger()
    result = run_pipeline(source_name, mode, datasets, with_validation, with_transform,
                          flow_run.id)

    for r in result.datasets:
        ingest, v = r.ingest, r.validation
        logger.info(
            "%-12s %s run=%s rows=%s | validation=%s valid=%s quarantined=%s | "
            "checkpoint=%s%s",
            r.dataset, mode, ingest.run_id if ingest else "-",
            ingest.rows_stored if ingest else 0,
            v.status if v else "-", v.rows_valid if v else "-", v.rows_quarantined if v else "-",
            v.checkpoint if v else "-", f" | PROBLEM: {r.problem}" if r.problem else "")
    if with_transform:
        _log_transform(logger, result.transform, result.transform_problem)

    if check_freshness:  # the Monitoring System: raise stale-data alerts (UC-16)
        from commercelake.core.alerts import check_freshness as raise_stale_alerts
        from commercelake.core.db import get_engine

        raised = raise_stale_alerts(get_engine())
        logger.info("freshness check: %s new stale-data alert(s)", len(raised))

    problems = [r.dataset for r in result.datasets if not r.ok]
    if result.transform_problem:
        problems.append("transform")
    if problems:
        raise RuntimeError(f"{len(problems)} step(s) had problems: {', '.join(problems)}")
    return result


@flow(name="transform-warehouse")
def transform_flow(verbose: bool = False) -> TransformSummary:
    """dbt build on its own: rebuild staging + warehouse from the valid raw data."""
    logger = get_run_logger()
    try:
        summary = run_transform(prefect_flow_run_id=flow_run.id, verbose=verbose)
    except TransformFailed as exc:
        _log_transform(logger, exc.summary, f"failed: {exc.summary.error}")
        raise RuntimeError(f"transform failed: {exc.summary.error}") from exc
    _log_transform(logger, summary, None)
    return summary


def _log_transform(logger, summary: TransformSummary | None, problem: str | None) -> None:
    if summary is None:
        logger.info("transform    %s", problem)
        return
    logger.info("transform    run=%s %s models=%s tests passed=%s failed=%s in %ss%s",
                summary.transform_run_id, summary.status, summary.models_built,
                summary.tests_passed, summary.tests_failed, summary.duration_seconds,
                f" | PROBLEM: {problem}" if problem else "")


def serve_incremental(source_name: str, every_minutes: int) -> None:
    """Run incremental loads + the warehouse transform on a timer, until stopped.

    Prefect registers a "deployment" with an interval schedule and this process
    executes each run. Every run shows up in the Prefect UI.
    """
    ingest_source_flow.serve(
        name=f"incremental-{source_name}",
        interval=timedelta(minutes=every_minutes),
        parameters={"source_name": source_name, "mode": "incremental",
                    "with_transform": True, "check_freshness": True},
    )
