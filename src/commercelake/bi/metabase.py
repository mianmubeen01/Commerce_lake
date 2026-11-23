"""Provision Metabase: the warehouse connection + the Sales and Customer dashboards.

    make metabase        (= docker compose exec api python -m commercelake.bi.metabase)

Idempotent: run it as often as you like. Everything lives in a "CommerceLake"
collection; cards and dashboards are found by name and updated in place.

Security: Metabase connects as the READ-ONLY role `commercelake_reader`
(migration 0005), so it can only SELECT from staging + warehouse. It never sees
raw (personal data), quarantine or meta.

Settings (env vars, .env):
  METABASE_URL           default http://metabase:3000 (inside Docker)
  MB_ADMIN_EMAIL         Metabase admin login. On a NEW Metabase this account is created.
  MB_ADMIN_PASSWORD
  READER_PASSWORD        the reader role's password (already in .env)
  POSTGRES_HOST/PORT/DB  where Metabase finds the warehouse (default postgres:5432)
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass, field
from typing import Any

import httpx

COLLECTION = "CommerceLake"
DATABASE_NAME = "CommerceLake warehouse"

# ---------------------------------------------------------------- SQL snippets
# Optional filters: Metabase drops a [[ ... ]] block when its variable is empty.
DATE_FILTER = "[[and date_day >= {{start}}]] [[and date_day <= {{end}}]]"
SEGMENT_FILTER = "[[and customer_segment = {{segment}}]]"
ORDER_FILTERS = ("[[and o.order_date >= {{start}}]] [[and o.order_date <= {{end}}]] "
                 "[[and c.segment = {{segment}}]]")
MONTH_FILTERS = ("[[and year_month >= to_char({{start}}::date, 'YYYY-MM')]] "
                 "[[and year_month <= to_char({{end}}::date, 'YYYY-MM')]] "
                 "[[and customer_segment = {{segment}}]]")
COHORT_FILTERS = ("[[and cohort_month >= to_char({{start}}::date, 'YYYY-MM')]] "
                  "[[and cohort_month <= to_char({{end}}::date, 'YYYY-MM')]] "
                  "[[and customer_segment = {{segment}}]]")


@dataclass
class CardSpec:
    name: str
    sql: str
    display: str
    size: tuple[int, int, int, int]               # col, row, width, height (24-col grid)
    settings: dict[str, Any] = field(default_factory=dict)
    description: str = ""


MONEY = {"column_settings": {}, "card.title": None}


def _scalar(name: str, sql: str, pos: tuple[int, int], description: str,
            prefix: str = "€", suffix: str = "", decimals: int | None = 0) -> CardSpec:
    settings: dict[str, Any] = {"scalar.prefix": prefix, "scalar.suffix": suffix}
    if decimals is not None:
        settings["scalar.decimals"] = decimals
    return CardSpec(name, sql, "scalar", (pos[0], pos[1], 6, 3), settings, description)


SALES_CARDS = [
    _scalar("Sales · Net revenue",
            f"select coalesce(sum(net_revenue), 0) as net_revenue from mart_sales_daily "
            f"where 1=1 {DATE_FILTER} {SEGMENT_FILTER}", (0, 0),
            "Gross revenue - discounts - refunds, completed/processing orders (docs/metrics.md)"),
    _scalar("Sales · Total orders",
            f"select coalesce(sum(orders), 0) as orders from mart_sales_daily "
            f"where 1=1 {DATE_FILTER} {SEGMENT_FILTER}", (6, 0), "Every order placed",
            prefix=""),
    _scalar("Sales · Average order value",
            f"select round(coalesce(sum(net_revenue) / nullif(sum(revenue_orders), 0), 0), 2) "
            f"as aov from mart_sales_daily where 1=1 {DATE_FILTER} {SEGMENT_FILTER}", (12, 0),
            "Net revenue / completed+processing orders", decimals=2),
    _scalar("Sales · Refunds",
            f"select coalesce(sum(refunds), 0) as refunds from mart_sales_daily "
            f"where 1=1 {DATE_FILTER} {SEGMENT_FILTER}", (18, 0),
            "Completed refunds of revenue orders, by order date"),
    CardSpec("Sales · Revenue by month",
             f"select date_trunc('month', date_day)::date as month, sum(gross_revenue) as gross, "
             f"sum(net_revenue) as net, sum(refunds) as refunds from mart_sales_daily "
             f"where 1=1 {DATE_FILTER} {SEGMENT_FILTER} group by 1 order by 1",
             "line", (0, 3, 16, 7),
             {"graph.dimensions": ["month"], "graph.metrics": ["gross", "net", "refunds"]}),
    CardSpec("Sales · Revenue by category",
             f"select category, sum(item_revenue) as revenue from mart_product_sales "
             f"where 1=1 {DATE_FILTER} {SEGMENT_FILTER} group by 1 order by 2 desc",
             "bar", (16, 3, 8, 7),
             {"graph.dimensions": ["category"], "graph.metrics": ["revenue"]}),
    CardSpec("Sales · Top 10 products",
             f"select product_name, category, brand, sum(units) as units, "
             f"sum(item_revenue) as revenue from mart_product_sales "
             f"where 1=1 {DATE_FILTER} {SEGMENT_FILTER} "
             f"group by 1, 2, 3 order by revenue desc limit 10",
             "table", (0, 10, 14, 7)),
    CardSpec("Sales · Orders by status",
             f"select o.status, count(*) as orders from fact_orders o "
             f"join dim_customer c using (customer_id) where 1=1 {ORDER_FILTERS} "
             f"group by 1 order by 2 desc",
             "pie", (14, 10, 10, 7),
             {"pie.dimension": "status", "pie.metric": "orders"}),
]

CUSTOMER_CARDS = [
    _scalar("Customers · Active customers",
            "select count(distinct o.customer_id) as active from fact_orders o "
            f"join dim_customer c using (customer_id) where o.status <> 'cancelled' "
            f"{ORDER_FILTERS}", (0, 0), "Customers with a non-cancelled order", prefix=""),
    _scalar("Customers · New customers",
            "select count(*) as new_customers from dim_customer c where c.first_order_date "
            "is not null [[and c.first_order_date >= {{start}}]] "
            "[[and c.first_order_date <= {{end}}]] [[and c.segment = {{segment}}]]", (6, 0),
            "First non-cancelled order in the period", prefix=""),
    _scalar("Customers · Repeat purchase rate",
            "select round(100.0 * count(*) filter (where c.order_count >= 2) "
            "/ nullif(count(*), 0), 1) as rate from dim_customer c where c.order_count > 0 "
            "[[and c.segment = {{segment}}]]", (12, 0),
            "Share of buying customers with 2+ orders (all time)", prefix="", suffix=" %",
            decimals=1),
    _scalar("Customers · Customer revenue",
            "select coalesce(sum(o.net_revenue), 0) as revenue from fact_orders o "
            f"join dim_customer c using (customer_id) where o.status <> 'cancelled' "
            f"{ORDER_FILTERS}", (18, 0), "Net revenue of customer orders"),
    CardSpec("Customers · New vs returning by month",
             "select year_month, sum(new_customers) as new, "
             "sum(returning_customers) as returning from mart_customer_monthly "
             f"where 1=1 {MONTH_FILTERS} group by 1 order by 1",
             "bar", (0, 3, 16, 7),
             {"graph.dimensions": ["year_month"], "graph.metrics": ["new", "returning"],
              "stackable.stack_type": "stacked"}),
    CardSpec("Customers · Revenue by segment",
             "select customer_segment as segment, sum(net_revenue) as revenue "
             f"from mart_customer_monthly where 1=1 {MONTH_FILTERS} group by 1 order by 2 desc",
             "pie", (16, 3, 8, 7), {"pie.dimension": "segment", "pie.metric": "revenue"}),
    CardSpec("Customers · Cohort retention (%)",
             "select cohort_month, sum(cohort_size) filter (where months_since_first = 0) "
             "as customers, " + ", ".join(
                 f"round(100.0 * sum(active_customers) filter (where months_since_first = {m}) "
                 f"/ nullif(sum(cohort_size) filter (where months_since_first = 0), 0), 1) "
                 f"as m{m}" for m in range(7)) +
             f" from mart_customer_cohorts where 1=1 {COHORT_FILTERS} "
             "group by 1 order by 1 desc",
             "table", (0, 10, 24, 8), {},
             "Cohort = month of the first non-cancelled order; mN = % active N months later"),
]

DASHBOARDS = {
    "CommerceLake · Sales": ("Revenue, orders and products (UC-11). Numbers come from "
                             "warehouse.mart_sales_daily / mart_product_sales.", SALES_CARDS),
    "CommerceLake · Customers": ("Acquisition, retention and cohorts (UC-12).", CUSTOMER_CARDS),
}

PARAMETERS = [
    {"id": "cl_start", "name": "Start date", "slug": "start", "type": "date/single"},
    {"id": "cl_end", "name": "End date", "slug": "end", "type": "date/single"},
    {"id": "cl_segment", "name": "Segment", "slug": "segment", "type": "category",
     "values_source_type": "static-list",
     "values_source_config": {"values": ["consumer", "business", "vip"]}},
]


def template_tags(sql: str) -> dict[str, Any]:
    tags = {}
    for name, kind, label in (("start", "date", "Start date"), ("end", "date", "End date"),
                              ("segment", "text", "Segment")):
        if "{{" + name + "}}" in sql:
            tags[name] = {"id": f"tag-{name}", "name": name, "display-name": label,
                          "type": kind}
    return tags


# ------------------------------------------------------------------ the client
class Metabase:
    def __init__(self, url: str, client: httpx.Client | None = None) -> None:
        self.http = client or httpx.Client(base_url=url, timeout=60)

    def call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.http.request(method, f"/api{path}", **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"Metabase {method} {path}: {response.status_code} "
                               f"{response.text[:300]}")
        return response.json() if response.content else None

    def login(self, email: str, password: str) -> None:
        props = self.call("GET", "/session/properties")
        if not props.get("has-user-setup"):
            session = self.call("POST", "/setup", json={
                "token": props["setup-token"],
                "user": {"email": email, "password": password, "first_name": "CommerceLake",
                         "last_name": "Admin", "site_name": "CommerceLake"},
                "prefs": {"site_name": "CommerceLake", "site_locale": "en",
                          "allow_tracking": False}})
            print(f"OK  Metabase set up, admin {email} created")
        else:
            session = self.call("POST", "/session", json={"username": email,
                                                          "password": password})
        self.http.headers["X-Metabase-Session"] = session["id"]

    def database(self, details: dict[str, Any]) -> int:
        existing = self.call("GET", "/database")
        for db in existing.get("data", existing) if isinstance(existing, dict) else existing:
            if db["name"] == DATABASE_NAME:
                self.call("PUT", f"/database/{db['id']}", json={"details": details})
                return db["id"]
        db = self.call("POST", "/database", json={"engine": "postgres", "name": DATABASE_NAME,
                                                  "details": details, "is_full_sync": True})
        print(f"OK  database '{DATABASE_NAME}' added (read-only reader role)")
        return db["id"]

    def collection(self) -> int:
        for c in self.call("GET", "/collection"):
            if c.get("name") == COLLECTION and not c.get("archived"):
                return c["id"]
        return self.call("POST", "/collection", json={"name": COLLECTION,
                                                      "color": "#2563EB"})["id"]

    def card(self, spec: CardSpec, database_id: int, collection_id: int) -> int:
        body = {"name": spec.name, "display": spec.display, "collection_id": collection_id,
                "description": spec.description or None,
                "visualization_settings": spec.settings,
                "dataset_query": {"type": "native", "database": database_id,
                                  "native": {"query": spec.sql,
                                             "template-tags": template_tags(spec.sql)}}}
        items = self.call("GET", f"/collection/{collection_id}/items",
                          params={"models": "card"})
        for item in items.get("data", items) if isinstance(items, dict) else items:
            if item["name"] == spec.name:
                self.call("PUT", f"/card/{item['id']}", json=body)
                return item["id"]
        return self.call("POST", "/card", json=body)["id"]

    def dashboard(self, name: str, description: str, cards: list[tuple[CardSpec, int]],
                  collection_id: int) -> int:
        items = self.call("GET", f"/collection/{collection_id}/items",
                          params={"models": "dashboard"})
        found = [i for i in (items.get("data", items) if isinstance(items, dict) else items)
                 if i["name"] == name]
        if found:
            dash_id = found[0]["id"]
        else:
            dash_id = self.call("POST", "/dashboard", json={
                "name": name, "description": description, "collection_id": collection_id,
                "parameters": PARAMETERS})["id"]
        dashcards = []
        for i, (spec, card_id) in enumerate(cards):
            col, row, width, height = spec.size
            mappings = [{"parameter_id": p["id"], "card_id": card_id,
                         "target": ["variable", ["template-tag", p["slug"]]]}
                        for p in PARAMETERS if p["slug"] in template_tags(spec.sql)]
            dashcards.append({"id": -(i + 1), "card_id": card_id, "col": col, "row": row,
                              "size_x": width, "size_y": height,
                              "parameter_mappings": mappings, "visualization_settings": {}})
        self.call("PUT", f"/dashboard/{dash_id}", json={
            "name": name, "description": description, "parameters": PARAMETERS,
            "dashcards": dashcards})
        return dash_id


def provision(mb: Metabase, email: str, password: str, details: dict[str, Any]) -> dict[str, int]:
    mb.login(email, password)
    database_id = mb.database(details)
    collection_id = mb.collection()
    out = {}
    for name, (description, specs) in DASHBOARDS.items():
        cards = [(spec, mb.card(spec, database_id, collection_id)) for spec in specs]
        out[name] = mb.dashboard(name, description, cards, collection_id)
        print(f"OK  dashboard '{name}' ({len(cards)} cards) -> /dashboard/{out[name]}")
    return out


def reader_details() -> dict[str, Any]:
    password = os.environ.get("READER_PASSWORD")
    if not password:
        raise SystemExit("READER_PASSWORD is not set (see .env.example)")
    return {"host": os.environ.get("MB_WAREHOUSE_HOST", os.environ.get("POSTGRES_HOST",
                                                                         "postgres")),
            "port": int(os.environ.get("MB_WAREHOUSE_PORT", os.environ.get("POSTGRES_PORT",
                                                                             "5432"))),
            "dbname": os.environ.get("POSTGRES_DB", "commercelake"),
            "user": "commercelake_reader", "password": password, "ssl": False,
            "schema-filters-type": "inclusion", "schema-filters-patterns": "warehouse",
            "additional-options": "options=-csearch_path%3Dwarehouse"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--url", default=os.environ.get("METABASE_URL", "http://metabase:3000"))
    p.add_argument("--email", default=os.environ.get("MB_ADMIN_EMAIL"))
    p.add_argument("--password", default=os.environ.get("MB_ADMIN_PASSWORD"))
    args = p.parse_args(argv)
    if not args.email or not args.password:
        print("Set MB_ADMIN_EMAIL and MB_ADMIN_PASSWORD (in .env). On a new Metabase this "
              "admin is created; otherwise use your existing Metabase admin login.",
              file=sys.stderr)
        return 2
    try:
        provision(Metabase(args.url), args.email, args.password, reader_details())
    except (RuntimeError, httpx.HTTPError) as exc:
        print(f"FAIL  {exc}", file=sys.stderr)
        return 1
    print(f"Open {os.environ.get('METABASE_PUBLIC_URL', 'http://localhost:3000')} "
          f"-> collection '{COLLECTION}'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
