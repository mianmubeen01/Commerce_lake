"""Apply a dataset's contract to a list of records.

A pure function: records in, decisions out. No database, no files, so it is
fast to test and easy to reason about. pipelines/validate.py does the I/O.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from commercelake.core.datasets import get_dataset
from commercelake.validation.rules import CONTRACTS


@dataclass(frozen=True)
class RawRecord:
    raw_id: int
    key: str | None            
    hash: str                 
    payload: dict[str, Any]
    position: int | None = None


@dataclass(frozen=True)
class Issue:
    rule: str                  
    field: str
    message: str
    value: str | None = None   

    def as_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "field": self.field, "message": self.message,
                "value": self.value}


@dataclass
class Outcome:
    valid: list[RawRecord] = field(default_factory=list)
    quarantined: list[tuple[RawRecord, list[Issue]]] = field(default_factory=list)
    results: dict[tuple[str, str], list[int]] = field(
        default_factory=lambda: defaultdict(lambda: [0, 0]))

    @property
    def checked(self) -> int:
        return len(self.valid) + len(self.quarantined)


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _short(value: Any, limit: int = 80) -> str | None:
    return None if value is None else str(value)[:limit]


def validate_records(
    dataset: str,
    records: list[RawRecord],
    reference_keys: dict[str, set[str]] | None = None,
) -> Outcome:
    """Check every record. `reference_keys[parent]` = valid keys of a parent dataset."""
    contract = CONTRACTS[dataset]
    key_label = "+".join(get_dataset(dataset).key_fields)
    reference_keys = reference_keys or {}
    missing_parents = [p for p in contract.parents if p not in reference_keys]
    if missing_parents:
        raise ValueError(f"reference_keys missing for: {', '.join(missing_parents)}")

    outcome = Outcome()
    issues_by_record: dict[int, list[Issue]] = defaultdict(list)

    # 1) Field checks: look at every field, collect ALL problems (not just the first).
    for record in records:
        found = issues_by_record[record.raw_id]
        for f in contract.fields:
            value = record.payload.get(f.name)

            if _is_empty(value):
                if f.required:
                    found.append(Issue("required", f.name, "is missing or empty"))
                outcome.results[("required", f.name)][0] += 1
                outcome.results[("required", f.name)][1] += int(f.required)
                continue
            outcome.results[("required", f.name)][0] += 1

            if f.check is not None:
                problem = f.check.fn(value)
                stats = outcome.results[(f.check.rule, f.name)]
                stats[0] += 1
                if problem:
                    stats[1] += 1
                    found.append(Issue(f.check.rule, f.name, problem, _short(value)))
                    continue  # a broken value cannot be looked up as a reference

            if f.references:
                stats = outcome.results[("reference", f.name)]
                stats[0] += 1
                if str(value) not in reference_keys[f.references]:
                    stats[1] += 1
                    found.append(Issue("reference", f.name,
                                       f"no valid {f.references} record with this key",
                                       _short(value)))

    # 2) Duplicates: the first time a key appears wins; later copies are quarantined.
    first_seen: dict[str, RawRecord] = {}
    for record in sorted(records, key=lambda r: r.raw_id):
        if record.key is None:
            continue  
        outcome.results[("duplicate", key_label)][0] += 1
        original = first_seen.setdefault(record.key, record)
        if original is not record:
            outcome.results[("duplicate", key_label)][1] += 1
            same = "same content" if original.hash == record.hash else "DIFFERENT content"
            where = f"row {original.position}" if original.position else f"raw id {original.raw_id}"
            issues_by_record[record.raw_id].append(
                Issue("duplicate", key_label, f"duplicate of {where} ({same})", record.key))

    # 3) Decide: any issue -> quarantine, else valid. Keep the input order.
    for record in records:
        issues = issues_by_record[record.raw_id]
        if issues:
            outcome.quarantined.append((record, issues))
        else:
            outcome.valid.append(record)
    return outcome
