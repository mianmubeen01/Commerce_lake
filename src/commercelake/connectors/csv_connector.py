"""Read datasets from a folder of CSV files (one file per dataset)."""

from __future__ import annotations

import csv
from collections.abc import Iterator
from pathlib import Path

from commercelake.connectors.base import Batch, ConnectionResult, Connector, SourceUnavailable
from commercelake.core.datasets import DATASETS, get_dataset


class CsvConnector(Connector):
    def __init__(self, path: str | Path, batch_size: int = 1000) -> None:
        self.path = Path(path)
        self.batch_size = batch_size

    def test_connection(self) -> ConnectionResult:
        if not self.path.is_dir():
            return ConnectionResult(False, f"Folder not found: {self.path}")
        found = self.list_datasets()
        if not found:
            return ConnectionResult(False, f"No known dataset files in {self.path}")
        return ConnectionResult(True, f"OK: {len(found)} dataset files found")

    def list_datasets(self) -> list[str]:
        if not self.path.is_dir():
            return []
        return [name for name in DATASETS if (self.path / f"{name}.csv").is_file()]

    def extract(self, dataset: str, since: str | None = None) -> Iterator[Batch]:
        cursor = get_dataset(dataset).cursor_field  # also rejects unknown datasets
        file = self.path / f"{dataset}.csv"
        if not file.is_file():
            raise SourceUnavailable(f"File not found: {file.name}")

        records: list[dict] = []
        positions: list[int] = []
        # utf-8-sig also accepts files saved by Excel (they start with a hidden BOM).
        with open(file, newline="", encoding="utf-8-sig") as fh:
            # Row 1 = first data row: the same numbering as the generator's manifest.
            for row_number, row in enumerate(csv.DictReader(fh), start=1):
                # CSV files cannot filter on the server side, so we filter here.
                # ISO-8601 UTC timestamps sort correctly as plain text.
                # Inclusive (>= since), same as the API: see core/checkpoints.py.
                if since is not None and (row.get(cursor) or "") < since:
                    continue
                records.append(row)
                positions.append(row_number)
                if len(records) >= self.batch_size:
                    yield Batch(records, file.name, positions)
                    records, positions = [], []
        if records:
            yield Batch(records, file.name, positions)
