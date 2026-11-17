"""Show the shop "as of" a date, so incremental loading has something to find.

The generator builds the FULL history once. This module hides everything
that had not happened yet on the `as_of` date:

  - customers, products, orders, order items: only if created by then
  - payments and refunds: only if they happened by then
  - an order's updated_at = its LAST event (order, payment, refund) by then

So when `as_of` moves forward, two things appear, just like in a real shop:
  - NEW records (new customers, new orders...)
  - CHANGED records (an old order gets a refund -> its updated_at moves forward)

With as_of = the generator's end date, the view is exactly the full dataset.
"""

from __future__ import annotations

from datetime import date


def cutoff(as_of: date) -> str:
    """End of that day in UTC, in the same text format the generator uses."""
    return f"{as_of.isoformat()}T23:59:59Z"


def as_of_view(tables: dict[str, list[dict]], as_of: date) -> dict[str, list[dict]]:
    cut = cutoff(as_of)

    def happened(ts: str) -> bool:
        return ts <= cut

    payments = [p for p in tables["payments"] if happened(p["payment_date"])]
    refunds = [r for r in tables["refunds"] if happened(r["refund_date"])]

    last_event: dict[str, str] = {}
    for event_time, order_id in [(p["payment_date"], p["order_id"]) for p in payments] + \
                                [(r["refund_date"], r["order_id"]) for r in refunds]:
        if event_time > last_event.get(order_id, ""):
            last_event[order_id] = event_time

    orders = []
    for o in tables["orders"]:
        if happened(o["order_date"]):
            orders.append({**o, "updated_at": max(o["order_date"],
                                                  last_event.get(o["order_id"], ""))})

    return {
        "products": [p for p in tables["products"] if happened(p["created_at"])],
        "customers": [c for c in tables["customers"] if happened(c["created_at"])],
        "orders": orders,
        "order_items": [i for i in tables["order_items"] if happened(i["created_at"])],
        "payments": payments,
        "refunds": refunds,
        "inventory": [s for s in tables["inventory"] if s["snapshot_date"] <= as_of.isoformat()],
    }
