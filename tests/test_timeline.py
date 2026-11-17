"""Unit tests: the "as of" view of the shop and the checkpoint helpers. No database."""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from commercelake.core.checkpoints import max_cursor, normalize_cursor
from commercelake.core.datasets import get_dataset
from commercelake.generator.__main__ import main
from commercelake.generator.core import GeneratorConfig, generate
from commercelake.generator.timeline import as_of_view, cutoff
from commercelake.mock_api.main import MockState, create_app

SMALL = GeneratorConfig(n_customers=150, n_products=60, n_orders=300)
SEP_30 = date(2026, 9, 30)


@pytest.fixture(scope="module")
def full():
    return generate(SMALL).tables


# ---------------------------------------------------------------- as_of_view
def test_as_of_end_date_is_the_full_dataset(full):
    assert as_of_view(full, SMALL.end_date) == full


def test_nothing_from_the_future_is_visible(full):
    view, cut = as_of_view(full, SEP_30), cutoff(SEP_30)
    assert all(o["order_date"] <= cut and o["updated_at"] <= cut for o in view["orders"])
    assert all(p["payment_date"] <= cut for p in view["payments"])
    assert all(r["refund_date"] <= cut for r in view["refunds"])
    assert all(c["created_at"] <= cut for c in view["customers"])
    assert all(s["snapshot_date"] <= "2026-09-30" for s in view["inventory"])


def test_every_reference_points_to_a_visible_parent(full):
    view = as_of_view(full, SEP_30)
    orders = {o["order_id"] for o in view["orders"]}
    assert {o["customer_id"] for o in view["orders"]} <= {c["customer_id"]
                                                        for c in view["customers"]}
    for child in ("order_items", "payments", "refunds"):
        assert {r["order_id"] for r in view[child]} <= orders, child


def test_moving_forward_creates_new_and_changed_records(full):
    before = {o["order_id"]: o for o in as_of_view(full, SEP_30)["orders"]}
    after = {o["order_id"]: o for o in full["orders"]}
    new = after.keys() - before.keys()
    changed = [k for k in before if after[k]["updated_at"] > before[k]["updated_at"]]
    assert new, "new orders should appear"
    assert changed, "some old orders should get a newer updated_at (payment/refund)"
    assert before.keys() <= after.keys(), "records never disappear"


def test_view_does_not_change_the_input(full):
    snapshot = json.dumps(full, default=str, sort_keys=True)
    as_of_view(full, SEP_30)
    assert json.dumps(full, default=str, sort_keys=True) == snapshot


def test_generator_cli_as_of(tmp_path):
    main(["--out", str(tmp_path), "--orders", "200", "--as-of", "2026-09-30"])
    manifest = json.loads((tmp_path / "_manifest.json").read_text())
    assert manifest["as_of"] == "2026-09-30"
    with pytest.raises(SystemExit):
        main(["--out", str(tmp_path), "--as-of", "2027-01-01"])  # after the end date


def test_mock_api_clock_moves_time(shop_key):
    state = MockState(api_key=shop_key, as_of=SEP_30)
    client = TestClient(create_app(state, SMALL))
    headers = {"X-API-Key": shop_key}

    def total_orders():
        body = client.get("/datasets", headers=headers).json()
        return {d["name"]: d["total"] for d in body["datasets"]}["orders"]

    before = total_orders()
    assert client.post("/_admin/clock", headers=headers).json()["as_of"] == "2026-10-31"
    assert total_orders() > before
    assert client.post("/_admin/clock?as_of=2027-01-01", headers=headers).status_code == 400


# ---------------------------------------------------------------- checkpoints
ORDERS, INVENTORY = get_dataset("orders"), get_dataset("inventory")


@pytest.mark.parametrize("value, expected", [
    ("2026-10-31T14:05:00Z", "2026-10-31T14:05:00Z"),
    ("2026-10-31T16:05:00+02:00", "2026-10-31T14:05:00Z"),   # converted to UTC
    ("2026-13-45T25:61:00Z", None),                          # not a date
    ("2026-10-31T14:05:00", None),                           # no timezone
    ("", None),
    (None, None),
])
def test_normalize_timestamp_cursor(value, expected):
    assert normalize_cursor(ORDERS, value) == expected


def test_normalize_date_cursor():
    assert normalize_cursor(INVENTORY, "2026-10-31") == "2026-10-31"
    assert normalize_cursor(INVENTORY, "2026-02-30") is None


def test_max_cursor_ignores_bad_values():
    rows = [{"updated_at": "2026-10-01T00:00:00Z"},
            {"updated_at": "2026-13-45T25:61:00Z"},   # would sort last as plain text
            {"updated_at": "2026-10-02T00:00:00+02:00"}]
    assert max_cursor(ORDERS, rows) == "2026-10-01T22:00:00Z"
    assert max_cursor(ORDERS, []) is None
