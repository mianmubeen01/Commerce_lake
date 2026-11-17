"""Unit tests for the rules and the validation engine. No database needed."""

import csv
import json
from collections import Counter

import pytest

from commercelake.core.datasets import DATASETS, get_dataset, record_key
from commercelake.validation.engine import RawRecord, validate_records
from commercelake.validation.rules import (
    CONTRACTS,
    decimal,
    integer,
    iso_date,
    one_of,
    text,
    timestamp,
)


# ------------------------------------------------------------------ checks
@pytest.mark.parametrize("check, good, bad", [
    (decimal("0"), ["0", "0.00", "19.99", 5], ["-0.01", "abc", "N/A", "NaN", "Infinity"]),
    (decimal("0", exclusive=True), ["0.01", "9.99"], ["0", "0.00", "-9.99"]),
    (integer(1), ["1", "3", 2], ["0", "-2", "2.5", "two"]),
    (timestamp(), ["2026-10-31T14:05:00Z", "2026-10-31T14:05:00+02:00"],
     ["2026-13-45T25:61:00Z", "not-a-date", "2026-10-31T14:05:00", "2026-10-31",
      "2099-01-01T00:00:00Z"]),
    (iso_date(), ["2026-10-31"], ["2026-02-30", "31.10.2026"]),
    (one_of("card", "paypal"), ["card"], ["Card", "cash"]),
    (text(r"ORD-\d+"), ["ORD-000001", "ORD-900012"], ["ord-1", "ORD-", "X-1"]),
])
def test_checks(check, good, bad):
    for value in good:
        assert check.fn(value) is None, f"{check.rule} should accept {value!r}"
    for value in bad:
        assert check.fn(value) is not None, f"{check.rule} should reject {value!r}"


# ------------------------------------------------------------------ engine
def order(n, **changes):
    payload = {"order_id": f"ORD-{n:06d}", "customer_id": "CUS-00001",
               "order_date": "2026-10-01T10:00:00Z", "status": "completed",
               "currency": "EUR", "discount_amount": "0.00",
               "updated_at": "2026-10-01T10:05:00Z", **changes}
    key = payload["order_id"] or None
    return RawRecord(n, key, json.dumps(payload, sort_keys=True), payload, n)


REFS = {"customers": {"CUS-00001"}}


def test_good_record_is_valid():
    out = validate_records("orders", [order(1)], REFS)
    assert len(out.valid) == 1 and not out.quarantined


def test_all_problems_in_a_record_are_listed():
    out = validate_records("orders", [order(1, discount_amount="-5", status="lost",
                                            customer_id="CUS-99999")], REFS)
    [(_, issues)] = out.quarantined
    assert {(i.field, i.rule) for i in issues} == {
        ("discount_amount", "decimal>=0"), ("status", "allowed values"),
        ("customer_id", "reference")}
    bad_value = next(i.value for i in issues if i.field == "customer_id")
    assert bad_value == "CUS-99999"  # the bad value is kept, so it is easy to fix


def test_empty_required_field():
    out = validate_records("orders", [order(1, order_date="  ")], REFS)
    [(_, [issue])] = out.quarantined
    assert (issue.rule, issue.field) == ("required", "order_date")


def test_optional_field_may_be_empty():
    customer = {"customer_id": "CUS-00001", "name": "A B", "email": "", "segment": "vip",
                "country": "EE", "city": "", "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z"}
    out = validate_records("customers", [RawRecord(1, "CUS-00001", "h", customer, 1)])
    assert len(out.valid) == 1


def test_duplicates_keep_the_first_and_say_if_content_differs():
    first, same, changed = order(1), order(2, order_id="ORD-000001"), \
        order(3, order_id="ORD-000001", status="cancelled")
    out = validate_records("orders", [first, same, changed], REFS)
    assert [r.raw_id for r in out.valid] == [1]
    messages = {r.raw_id: issues[0].message for r, issues in out.quarantined}
    assert messages[2] == "duplicate of row 1 (same content)"
    assert messages[3] == "duplicate of row 1 (DIFFERENT content)"


def test_missing_parent_keys_is_a_programming_error():
    with pytest.raises(ValueError, match="customers"):
        validate_records("orders", [order(1)], {})


def test_results_count_checked_and_failed():
    out = validate_records("orders", [order(1), order(2, discount_amount="abc")], REFS)
    assert out.results[("decimal>=0", "discount_amount")] == [2, 1]
    assert out.results[("required", "order_id")] == [2, 0]
    assert out.results[("duplicate", "order_id")] == [2, 0]


# --------------------------------------------- the whole generated dataset
def test_engine_finds_exactly_the_manifest_bad_rows(source_files):
    """The key test: every bad row the generator added is caught, and nothing else."""
    manifest = json.loads((source_files / "_manifest.json").read_text())
    expected = Counter(m["table"] for m in manifest["bad_rows"])
    expected_positions = {(m["table"], m["row_number"]) for m in manifest["bad_rows"]
                          if m["issue"] != "duplicate_row"}

    valid_keys: dict[str, set[str]] = {}
    found_positions = set()
    for dataset in DATASETS:  # parents first
        with open(source_files / f"{dataset}.csv", newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        records = [RawRecord(i, record_key(get_dataset(dataset), r),
                             json.dumps(r, sort_keys=True), r, i)
                   for i, r in enumerate(rows, start=1)]
        out = validate_records(dataset, records,
                               {p: valid_keys[p] for p in CONTRACTS[dataset].parents})
        valid_keys[dataset] = {r.key for r in out.valid}

        assert len(out.quarantined) == expected.get(dataset, 0), dataset
        for rec, issues in out.quarantined:
            if issues[0].rule != "duplicate":
                found_positions.add((dataset, rec.position))

    assert found_positions == expected_positions
