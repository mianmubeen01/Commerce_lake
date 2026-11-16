"""One dataset, end to end: ingest, then validate exactly that ingestion run.

Plain Python (no Prefect), so the CLI's --no-prefect mode and tests can use it.
"""

from __future__ import annotations

from dataclasses import dataclass

from commercelake.pipelines.ingest import IngestionFailed, RunSummary, run_ingestion
from commercelake.pipelines.validate import (
    ValidationError,
    ValidationFailed,
    ValidationSummary,
    run_validation,
)


@dataclass
class DatasetResult:
    dataset: str
    ingest: RunSummary | None = None
    validation: ValidationSummary | None = None
    problem: str | None = None

    @property
    def ok(self) -> bool:
        return self.problem is None


def ingest_and_validate(source_name: str, dataset: str, mode: str = "historical",
                        validate: bool = True,
                        prefect_flow_run_id: str | None = None) -> DatasetResult:
    """Ingest one dataset, then validate exactly that ingestion run."""
    result = DatasetResult(dataset)
    try:
        result.ingest = run_ingestion(source_name, dataset, mode,
                                      prefect_flow_run_id=prefect_flow_run_id)
    except IngestionFailed as exc:
        result.ingest, result.problem = exc.summary, f"ingest failed: {exc.summary.error}"
        return result  
    if not validate:
        return result
    try:
        result.validation = run_validation(source_name, dataset, result.ingest.run_id)
    except ValidationFailed as exc:
        result.validation, result.problem = exc.summary, f"validation failed: {exc.summary.error}"
    except ValidationError as exc:
        result.problem = f"validation not started: {exc}"
    return result
