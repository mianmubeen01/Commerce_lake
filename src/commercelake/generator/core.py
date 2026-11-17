"""Generate a clean, realistic e-commerce dataset.

Everything here is a *pure function* of the config: same config -> same data.
No files are written here (that is done in __main__.py), so tests and the
mock API can call `generate()` directly.
"""

from __future__ import annotations

import random
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import accumulate

from faker import Faker

CENT = Decimal("0.01")

# category -> (brands, price range in EUR)
CATALOG: dict[str, tuple[list[str], tuple[int, int]]] = {
    "Electronics": (["Voltix", "Nordtek", "Lumeo"], (20, 600)),
    "Home & Kitchen": (["Casora", "Hearthly", "Kivi"], (8, 250)),
    "Clothing": (["Northwear", "Saltline", "Urbanthread"], (12, 180)),
    "Sports": (["Peakform", "Trailo", "Ridgeback"], (10, 300)),
    "Beauty": (["Glowa", "Puremint", "Velle"], (5, 90)),
    "Books": (["Inkwell Press", "Paperlane", "Folio House"], (6, 45)),
}

# Most customers are consumers; a few are business buyers or VIPs.
SEGMENTS = [("consumer", 0.80), ("business", 0.12), ("vip", 0.08)]

COUNTRIES = [("EE", "et_EE", 0.30), ("FI", "fi_FI", 0.25), ("DE", "de_DE", 0.25),
             ("SE", "sv_SE", 0.20)]

# Real cities per country. (Faker's Estonian locale has no city list and
# invents English names like "Lake Katrinbury".) Bigger cities appear more often.
CITIES = {
    "EE": [("Tallinn", 5), ("Tartu", 2), ("Narva", 1), ("Pärnu", 1)],
    "FI": [("Helsinki", 5), ("Espoo", 2), ("Tampere", 2), ("Turku", 1), ("Oulu", 1)],
    "DE": [("Berlin", 4), ("Hamburg", 2), ("Munich", 2), ("Cologne", 1), ("Leipzig", 1)],
    "SE": [("Stockholm", 5), ("Gothenburg", 2), ("Malmö", 2), ("Uppsala", 1)],
}

PAYMENT_METHODS = [("card", 0.70), ("paypal", 0.20), ("bank_transfer", 0.10)]
REFUND_REASONS = ["damaged", "wrong_item", "not_as_described", "changed_mind"]


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 42
    # The spec asks for at least 1,000 orders, customers and products.
    n_customers: int = 2000
    n_products: int = 1000
    n_orders: int = 4000
    # A fixed "today". Using datetime.now() would give different data every day.
    end_date: date = date(2026, 10, 31)
    history_days: int = 540           # about 18 months of history
    inventory_weeks: int = 12         # weekly stock snapshots
    bad_row_rate: float = 0.02        # share of extra bad rows (see bad_rows.py)


@dataclass
class Dataset:
    """One list of rows (dicts) per table. Column order = dict key order."""
    tables: dict[str, list[dict]] = field(default_factory=dict)


def money(value: float | Decimal) -> Decimal:
    """Round to cents the way accountants do (0.005 -> 0.01)."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def iso(ts: datetime) -> str:
    """UTC timestamp as ISO 8601 text, e.g. 2026-10-31T14:05:00Z."""
    return ts.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def weighted(rng: random.Random, options: list[tuple]) -> tuple:
    """Pick one option; the LAST element of each tuple is its weight."""
    return rng.choices(options, weights=[o[-1] for o in options], k=1)[0]


def generate(config: GeneratorConfig) -> Dataset:
    rng = random.Random(config.seed)
    end = datetime.combine(config.end_date, time(23, 59, 59), tzinfo=UTC)
    start = end - timedelta(days=config.history_days)

    def random_ts(after: datetime, before: datetime = end) -> datetime:
        seconds = int((before - after).total_seconds())
        return after + timedelta(seconds=rng.randint(0, max(seconds, 0)))

    fakers: dict[str, Faker] = {}
    for _, locale, _ in COUNTRIES:
        f = Faker(locale)
        f.seed_instance(config.seed)
        fakers[locale] = f

    products = _products(config, rng, start)
    customers = _customers(config, rng, fakers, start, random_ts)
    orders, items, payments, refunds = _orders(config, rng, customers, products, start, end)
    inventory = _inventory(config, rng, products)

    return Dataset(tables={
        "products": products,
        "customers": customers,
        "orders": orders,
        "order_items": items,
        "payments": payments,
        "refunds": refunds,
        "inventory": inventory,
    })


# ---------------------------------------------------------------- products
def _products(config, rng, start) -> list[dict]:
    adjectives = ["Classic", "Pro", "Eco", "Smart", "Compact", "Premium", "Everyday", "Ultra"]
    nouns = {
        "Electronics": ["Headphones", "Speaker", "Charger", "Smartwatch", "Keyboard"],
        "Home & Kitchen": ["Kettle", "Pan Set", "Blender", "Lamp", "Knife Set"],
        "Clothing": ["Jacket", "Hoodie", "Sneakers", "T-Shirt", "Scarf"],
        "Sports": ["Yoga Mat", "Bike Helmet", "Running Shoes", "Dumbbells", "Backpack"],
        "Beauty": ["Face Cream", "Shampoo", "Serum", "Lip Balm", "Body Lotion"],
        "Books": ["Cookbook", "Novel", "Travel Guide", "Notebook", "Workbook"],
    }
    rows = []
    for i in range(1, config.n_products + 1):
        category = rng.choice(list(CATALOG))
        brands, (low, high) = CATALOG[category]
        created = start - timedelta(days=rng.randint(0, 365), seconds=rng.randint(0, 86_399))
        rows.append({
            "product_id": f"PRD-{i:05d}",
            "name": f"{rng.choice(adjectives)} {rng.choice(nouns[category])}",
            "category": category,
            "brand": rng.choice(brands),
            # Triangular: most products are cheap, a few are expensive (like a real shop).
            "price": money(rng.triangular(low, high, low + (high - low) * 0.05)),
            "created_at": iso(created),
            "updated_at": iso(created),
        })
    return rows


# --------------------------------------------------------------- customers
def _customers(config, rng, fakers, start, random_ts) -> list[dict]:
    rows = []
    for i in range(1, config.n_customers + 1):
        country, locale, _ = weighted(rng, COUNTRIES)
        fake = fakers[locale]
        first, last = fake.first_name(), fake.last_name()
        created = random_ts(start)
        rows.append({
            "customer_id": f"CUS-{i:05d}",
            "name": f"{first} {last}",
            "email": f"{first}.{last}.{i}@example.com".lower().replace(" ", ""),
            "segment": weighted(rng, SEGMENTS)[0],
            "country": country,
            "city": weighted(rng, CITIES[country])[0],
            "created_at": iso(created),
            "updated_at": iso(created),
        })
    return rows


# ------------------------------------------- orders, items, payments, refunds
def _orders(config, rng, customers, products, start, end):
    # Three kinds of customers, like a real shop: most buy once (or never),
    # some come back, and a small loyal group buys often.
    by_signup = sorted(customers, key=lambda c: c["created_at"])
    loyalty = [weighted(rng, [(0.15, 0.65), (1.0, 0.27), (5.0, 0.08)])[0] for _ in by_signup]
    signup_times = [_parse(c["created_at"]) for c in by_signup]
    cumulative = list(accumulate(loyalty))

    # 1) Pick WHEN each order happens. Triangular with the peak at "today" =
    #    a shop that grows steadily. The first 30 days have no orders (no customers yet).
    first_order = start + timedelta(days=30)
    span = (end - first_order).total_seconds()
    times = sorted(
        first_order + timedelta(seconds=rng.triangular(0, span, span))
        for _ in range(config.n_orders)
    )

    # 2) Pick WHO orders: only customers who had already signed up at that time,
    #    weighted by loyalty. bisect finds them fast because the list is sorted.
    planned = []
    for ordered_at in times:
        n = bisect_right(signup_times, ordered_at)
        if n == 0:  # nobody has signed up yet: give it to the first customer, at signup
            ordered_at, n = signup_times[0], 1
        pick = rng.random() * cumulative[n - 1]
        customer = by_signup[min(bisect_right(cumulative, pick), n - 1)]
        planned.append((ordered_at, customer))
    planned.sort(key=lambda p: (p[0], p[1]["customer_id"]))

    orders, items, payments, refunds = [], [], [], []
    item_seq = pay_seq = ref_seq = 0

    for i, (ordered_at, customer) in enumerate(planned, start=1):
        age_days = (end - ordered_at).days

        # Recent orders may still be open; older ones are finished.
        if age_days < 3:
            status = weighted(rng, [("pending", 0.4), ("processing", 0.6)])[0]
        else:
            status = weighted(rng, [("completed", 0.93), ("cancelled", 0.07)])[0]

        # 1-4 different products per order
        order_id = f"ORD-{i:06d}"
        gross = Decimal("0")
        for product in rng.sample(products, k=rng.choice([1, 1, 1, 1, 2, 2, 3])):
            item_seq += 1
            qty = rng.choice([1, 1, 1, 1, 2, 2, 3])
            items.append({
                "order_item_id": f"ITM-{item_seq:07d}",
                "order_id": order_id,
                "product_id": product["product_id"],
                "quantity": qty,
                "unit_price": product["price"],
                "created_at": iso(ordered_at),
            })
            gross += product["price"] * qty

        # 20% of orders use a 5-15% discount code.
        discount = money(gross * Decimal(str(rng.uniform(0.05, 0.15)))) if rng.random() < 0.2 \
            else Decimal("0.00")
        net = gross - discount
        order_updated = ordered_at

        # Payments: sometimes the first try fails and the customer retries.
        if status != "pending":
            first_try = ordered_at + timedelta(minutes=rng.randint(1, 30))
            method = weighted(rng, PAYMENT_METHODS)[0]
            failed_first = rng.random() < 0.04
            paid_at = first_try + timedelta(minutes=rng.randint(2, 20)) if failed_first \
                else first_try
            if paid_at > end:
                # Ordered just before the end date and not paid yet: still pending.
                # (Without this, a payment would exist AFTER the end of the data.)
                status = "pending"
            else:
                if failed_first:
                    pay_seq += 1
                    payments.append(_payment(pay_seq, order_id, net, method, "failed",
                                             first_try))
                pay_seq += 1
                final_status = "refunded" if status == "cancelled" else "succeeded"
                payments.append(_payment(pay_seq, order_id, net, method, final_status, paid_at))
                order_updated = paid_at

        # Refunds: about 6% of completed orders, full or partial, 2-30 days later.
        if status == "completed" and rng.random() < 0.06:
            refund_at = ordered_at + timedelta(days=rng.randint(2, 30))
            if refund_at < end:
                ref_seq += 1
                share = Decimal("1") if rng.random() < 0.6 else Decimal(str(rng.uniform(0.2, 0.8)))
                refunds.append({
                    "refund_id": f"REF-{ref_seq:06d}",
                    "order_id": order_id,
                    "refund_amount": money(net * share),
                    "reason": rng.choice(REFUND_REASONS),
                    "status": "completed",
                    "refund_date": iso(refund_at),
                    "updated_at": iso(refund_at),
                })
                order_updated = refund_at

        orders.append({
            "order_id": order_id,
            "customer_id": customer["customer_id"],
            "order_date": iso(ordered_at),
            "status": status,
            "currency": "EUR",
            "discount_amount": discount,
            "updated_at": iso(order_updated),
        })

    return orders, items, payments, refunds


def _payment(seq, order_id, amount, method, status, ts) -> dict:
    return {
        "payment_id": f"PAY-{seq:06d}",
        "order_id": order_id,
        "amount": amount,
        "method": method,
        "status": status,
        "payment_date": iso(ts),
        "updated_at": iso(ts),
    }


# --------------------------------------------------------------- inventory
def _inventory(config, rng, products) -> list[dict]:
    rows = []
    for week in range(config.inventory_weeks, 0, -1):
        snapshot = config.end_date - timedelta(weeks=week - 1)
        for p in products:
            rows.append({
                "product_id": p["product_id"],
                "available_quantity": max(0, int(rng.gauss(60, 35))),
                "snapshot_date": snapshot.isoformat(),
            })
    return rows
