"""Prefect flows: thin wrappers around the plain functions in ingest.py.

Prefect adds the UI, logs, scheduling (Day 4) and run history in Prefect's own
database. Our own meta.pipeline_runs table stays the source of truth for the app.
"""

from __future__ import annotations

from prefect import flow, get_run_logger
from prefect.runtime import flow_run

from commercelake.core.datasets import DATASETS
from commercelake.pipelines.ingest import IngestionFailed, RunSummary, run_ingestion


@flow(name="ingest-dataset")
def ingest_dataset_flow(source_name: str, dataset: str, mode: str = "historical") -> RunSummary:
    logger = get_run_logger()
    summary = run_ingestion(source_name, dataset, mode, prefect_flow_run_id=flow_run.id)
    logger.info("Run %s: %s rows stored from %s.%s in %.1fs", summary.run_id,
                summary.rows_stored, source_name, dataset, summary.duration_seconds)
    return summary


@flow(name="ingest-source")
def ingest_source_flow(source_name: str, datasets: list[str] | None = None,
                       mode: str = "historical") -> list[RunSummary]:
    """Ingest several datasets. One failing dataset does not stop the others,
    but the flow is marked failed at the end if any dataset failed."""
    logger = get_run_logger()
    results: list[RunSummary] = []
    for dataset in datasets or list(DATASETS):
        try:
            results.append(run_ingestion(source_name, dataset, mode,
                                         prefect_flow_run_id=flow_run.id))
        except IngestionFailed as exc:
            logger.error("Run %s for %s failed: %s", exc.summary.run_id, dataset,
                         exc.summary.error)
            results.append(exc.summary)

    for r in results:
        logger.info("%-12s run=%-4s %-8s rows=%s", r.dataset, r.run_id, r.status, r.rows_stored)
    failed = [r.dataset for r in results if r.status == "failed"]
    if failed:
        raise RuntimeError(f"{len(failed)} dataset(s) failed: {', '.join(failed)}")
    return results
