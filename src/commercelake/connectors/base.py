"""The shape every connector must have.

The pipeline only talks to this interface, so it never needs to know whether
data comes from a CSV file, an API, or (later) something else.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field


@dataclass
class ConnectionResult:
    ok: bool
    message: str         


@dataclass
class Batch:
    """A group of records read together (one CSV chunk or one API page).

    `positions[i]` says where `records[i]` was in the source (CSV row number or
    API result index). Kept beside the record, never mixed into the source data.
    """
    records: list[dict]
    location: str                                     
    positions: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.positions and len(self.positions) != len(self.records):
            raise ValueError("positions and records must have the same length")


class ConnectorError(Exception):
    """Base error. The message must be safe to log (no secrets, no full URLs with keys)."""


class SourceUnavailable(ConnectorError):
    """Could not reach the source (network down, server error, missing folder)."""


class AuthenticationFailed(ConnectorError):
    """The source rejected our credentials."""


class Connector(ABC):
    @abstractmethod
    def test_connection(self) -> ConnectionResult:
        """Check we can reach the source. Must NOT read or store any data (UC-02)."""

    @abstractmethod
    def list_datasets(self) -> list[str]:
        """Datasets this source can provide."""

    @abstractmethod
    def extract(self, dataset: str, since: str | None = None) -> Iterator[Batch]:
        """Yield records in batches. `since` = only records changed after this value."""
