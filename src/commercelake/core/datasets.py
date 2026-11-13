"""The 7 datasets CommerceLake knows about, defined in ONE place.

Connectors, the mock API, the raw tables and (later) validation all read
from here, so adding a dataset means changing one file.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class DatasetSpec:
    name: str
    key_fields: tuple[str, ...]  
    cursor_field: str             


DATASETS: dict[str, DatasetSpec] = {
    spec.name: spec
    for spec in [
        DatasetSpec("products", ("product_id",), "updated_at"),
        DatasetSpec("customers", ("customer_id",), "updated_at"),
        DatasetSpec("orders", ("order_id",), "updated_at"),
        DatasetSpec("order_items", ("order_item_id",), "created_at"),
        DatasetSpec("payments", ("payment_id",), "updated_at"),
        DatasetSpec("refunds", ("refund_id",), "updated_at"),
        DatasetSpec("inventory", ("product_id", "snapshot_date"), "snapshot_date"),
    ]
}


def get_dataset(name: str) -> DatasetSpec:
    try:
        return DATASETS[name]
    except KeyError:
        raise ValueError(f"Unknown dataset '{name}'. Known: {', '.join(DATASETS)}") from None


def record_key(spec: DatasetSpec, record: dict) -> str | None:
    """The business key of a record, or None if any part is empty/missing."""
    parts = [str(record.get(f) or "").strip() for f in spec.key_fields]
    return "|".join(parts) if all(parts) else None
