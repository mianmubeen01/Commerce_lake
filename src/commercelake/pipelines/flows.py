"""Prefect flows: thin wrappers around the plain function in run.py.

Prefect adds the UI, logs, scheduling (Day 4) and run history in Prefect's own
database. Our own meta tables stay the source of truth for the app.
"""

from __future__ import annotations

from datetime import timedelta

from prefect import flow, get_run_logger
from prefect.runtime import flow_run

from commercelake.core.datasets import DATASETS
from commercelake.pipelines.run import DatasetResult, ingest_and_validate


@flow(name="ingest-dataset")
def ingest_dataset_flow(source_name: str, dataset: str, mode: str = "historical",
                        with_validation: bool = True) -> DatasetResult:
    result = ingest_and_validate(source_name, dataset, mode, with_validation, flow_run.id)
    if not result.ok:
        raise RuntimeError(f"{dataset}: {result.problem}")
    return result


@flow(name="ingest-source")
def ingest_source_flow(source_name: str, datasets: list[str] | None = None,
                       mode: str = "historical",
                       with_validation: bool = True) -> list[DatasetResult]:
    """Ingest (and validate) several datasets, parents first.

    One failing dataset does not stop the others, but the flow is marked
    failed at the end if any dataset had a problem.
    """
    logger = get_run_logger()
    wanted = set(datasets or DATASETS)
    ordered = [d for d in DATASETS if d in wanted] 

    results = []
    for dataset in ordered:
        r = ingest_and_validate(source_name, dataset, mode, with_validation, flow_run.id)
        results.append(r)
        ingest = r.ingest
        v = r.validation
        logger.info(
            "%-12s %s run=%s rows=%s | validation=%s valid=%s quarantined=%s | "
            "checkpoint=%s%s",
            dataset, mode, ingest.run_id if ingest else "-", ingest.rows_stored if ingest else 0,
            v.status if v else "-", v.rows_valid if v else "-", v.rows_quarantined if v else "-",
            v.checkpoint if v else "-", f" | PROBLEM: {r.problem}" if r.problem else "")

    failed = [r.dataset for r in results if not r.ok]
    if failed:
        raise RuntimeError(f"{len(failed)} dataset(s) had problems: {', '.join(failed)}")
    return results


def serve_incremental(source_name: str, every_minutes: int) -> None:
    """Run incremental loads for a source on a timer, until stopped (Ctrl+C).

    Prefect registers a "deployment" with an interval schedule and this process
    executes each run. Every run shows up in the Prefect UI.
    """
    ingest_source_flow.serve(
        name=f"incremental-{source_name}",
        interval=timedelta(minutes=every_minutes),
        parameters={"source_name": source_name, "mode": "incremental"},
    )
