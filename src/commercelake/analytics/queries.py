"""Sales and customer analytics (UC-11, UC-12), computed from the warehouse only.

Every metric is defined ONCE here and in docs/metrics.md; the web dashboards, the
CSV exports and the tests all call these functions, so what is exported is exactly
what is displayed. The queries read the marts (pre-aggregated by dbt) and the
facts/dimensions, through the read-only reader role (see api/routers/warehouse.py).

Filters (all optional):
  start, end   inclusive order dates (UTC). Default: the last 90 days that have data.
  segment      customer segment (e.g. "consumer")
  grain        day | week | month, for time series
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text

GRAINS = ("day", "week", "month")
DEFAULT_DAYS = 90
MAX_COHORT_OFFSET = 12


@dataclass(frozen=True)
class Filters:
    start: date
    end: date
    segment: str | None = None
    grain: str = "month"

    @property
    def params(self) -> dict[str, Any]:
        return {"start": self.start, "end": self.end, "segment": self.segment}

    def previous(self) -> Filters:
        """The period of the same length right before this one (for 'vs previous')."""
        days = (self.end - self.start).days + 1
        return Filters(self.start - timedelta(days=days), self.start - timedelta(days=1),
                       self.segment, self.grain)


SEGMENT = "(cast(:segment as text) is null or {col} = :segment)"


def _num(value: Any) -> float | int | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        # sum() of integer counts comes back as numeric with no scale: keep it an int.
        if value.as_tuple().exponent >= 0:
            return int(value)
        return float(round(value, 4))
    return value


def _rows(conn: Connection, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    result = conn.execute(text(sql), params)
    keys = list(result.keys())
    return [{k: _num(v) if not isinstance(v, (str, date)) else
             (v.isoformat() if isinstance(v, date) else v)
             for k, v in zip(keys, row, strict=True)} for row in result]


# ------------------------------------------------------------------------ meta
def data_range(conn: Connection) -> tuple[date | None, date | None]:
    return tuple(conn.execute(text(
        "select min(order_date), max(order_date) from fact_orders")).one())  # type: ignore


def resolve_filters(conn: Connection, start: date | None, end: date | None,
                    segment: str | None, grain: str = "month") -> Filters:
    """Fill in defaults: the period ends at the newest order (synthetic data does not
    end 'today') and covers DEFAULT_DAYS days."""
    if grain not in GRAINS:
        raise ValueError(f"grain must be one of: {', '.join(GRAINS)}")
    _, newest = data_range(conn)
    end = end or newest or date.today()
    start = start or end - timedelta(days=DEFAULT_DAYS - 1)
    if start > end:
        raise ValueError("start must be on or before end")
    if (end - start).days > 3660:
        raise ValueError("The period can be at most 10 years")
    return Filters(start, end, segment or None, grain)


def options(conn: Connection) -> dict[str, Any]:
    """What the filter controls can offer: segments, categories, data range."""
    first, last = data_range(conn)
    segments = list(conn.scalars(text(
        "select distinct segment from dim_customer where segment is not null order by 1")))
    categories = list(conn.scalars(text(
        "select distinct category from dim_product where category is not null order by 1")))
    return {"segments": segments, "categories": categories,
            "min_date": first.isoformat() if first else None,
            "max_date": last.isoformat() if last else None}


# ------------------------------------------------------------------------ sales
def sales_kpis(conn: Connection, f: Filters) -> dict[str, Any]:
    row = _rows(conn, f"""
        select coalesce(sum(orders), 0)          as total_orders,
               coalesce(sum(revenue_orders), 0)  as revenue_orders,
               coalesce(sum(cancelled_orders), 0) as cancelled_orders,
               coalesce(sum(units), 0)           as units,
               coalesce(sum(gross_revenue), 0)   as gross_revenue,
               coalesce(sum(discounts), 0)       as discounts,
               coalesce(sum(refunds), 0)         as refunds,
               coalesce(sum(net_revenue), 0)     as net_revenue,
               coalesce(sum(paid_amount), 0)     as paid_amount
        from mart_sales_daily
        where date_day between :start and :end and {SEGMENT.format(col='customer_segment')}
    """, f.params)[0]
    row["average_order_value"] = (round(row["net_revenue"] / row["revenue_orders"], 2)
                                  if row["revenue_orders"] else 0.0)
    return row


def sales_series(conn: Connection, f: Filters) -> list[dict[str, Any]]:
    return _rows(conn, f"""
        select date_trunc('{f.grain}', date_day)::date as period,
               sum(orders)          as orders,
               sum(revenue_orders)  as revenue_orders,
               sum(gross_revenue)   as gross_revenue,
               sum(discounts)       as discounts,
               sum(refunds)         as refunds,
               sum(net_revenue)     as net_revenue
        from mart_sales_daily
        where date_day between :start and :end and {SEGMENT.format(col='customer_segment')}
        group by 1 order by 1
    """, f.params)


def top_products(conn: Connection, f: Filters, limit: int = 10) -> list[dict[str, Any]]:
    return _rows(conn, f"""
        select product_id, product_name, category, brand,
               sum(units) as units, sum(orders) as orders, sum(item_revenue) as item_revenue
        from mart_product_sales
        where date_day between :start and :end and {SEGMENT.format(col='customer_segment')}
        group by 1, 2, 3, 4
        order by item_revenue desc, product_id
        limit :limit
    """, f.params | {"limit": limit})


def sales_by_category(conn: Connection, f: Filters) -> list[dict[str, Any]]:
    return _rows(conn, f"""
        select category, sum(units) as units, sum(item_revenue) as item_revenue
        from mart_product_sales
        where date_day between :start and :end and {SEGMENT.format(col='customer_segment')}
        group by 1 order by item_revenue desc
    """, f.params)


def orders_by_status(conn: Connection, f: Filters) -> list[dict[str, Any]]:
    return _rows(conn, f"""
        select o.status, count(*) as orders, sum(o.net_amount) as order_value
        from fact_orders o join dim_customer c using (customer_id)
        where o.order_date between :start and :end and {SEGMENT.format(col='c.segment')}
        group by 1 order by orders desc
    """, f.params)


def sales_by_segment(conn: Connection, f: Filters) -> list[dict[str, Any]]:
    return _rows(conn, f"""
        select customer_segment as segment, sum(orders) as orders,
               sum(net_revenue) as net_revenue
        from mart_sales_daily
        where date_day between :start and :end and {SEGMENT.format(col='customer_segment')}
        group by 1 order by net_revenue desc
    """, f.params)


def sales_dashboard(conn: Connection, f: Filters) -> dict[str, Any]:
    kpis = sales_kpis(conn, f)
    return {
        "filters": _filters_out(f),
        "has_data": kpis["total_orders"] > 0,
        "kpis": kpis,
        "previous": sales_kpis(conn, f.previous()),
        "series": sales_series(conn, f),
        "top_products": top_products(conn, f),
        "by_category": sales_by_category(conn, f),
        "by_status": orders_by_status(conn, f),
        "by_segment": sales_by_segment(conn, f),
    }


# --------------------------------------------------------------------- customers
def customer_kpis(conn: Connection, f: Filters) -> dict[str, Any]:
    seg = SEGMENT.format(col="c.segment")
    row = _rows(conn, f"""
        with active as (
            select o.customer_id, sum(o.net_revenue) as revenue
            from fact_orders o join dim_customer c using (customer_id)
            where o.status <> 'cancelled' and o.order_date between :start and :end and {seg}
            group by 1
        ),
        lifetime as (
            select o.customer_id, count(*) as orders
            from fact_orders o join active a using (customer_id)
            where o.status <> 'cancelled' and o.order_date <= :end
            group by 1
        )
        select
            (select count(*) from dim_customer c where c.signup_date <= :end and {seg})
                                                                    as total_customers,
            (select count(*) from dim_customer c
              where c.first_order_date between :start and :end and {seg})
                                                                    as new_customers,
            (select count(*) from active)                           as active_customers,
            (select count(*) from active a join dim_customer c using (customer_id)
              where c.first_order_date < :start)                    as returning_customers,
            (select count(*) from lifetime where orders >= 2)       as repeat_customers,
            (select coalesce(sum(revenue), 0) from active)          as customer_revenue
    """, f.params)[0]
    active = row["active_customers"]
    row["repeat_purchase_rate"] = round(row["repeat_customers"] / active, 4) if active else 0.0
    row["revenue_per_customer"] = round(row["customer_revenue"] / active, 2) if active else 0.0
    return row


def customers_monthly(conn: Connection, f: Filters) -> list[dict[str, Any]]:
    return _rows(conn, f"""
        select year_month, sum(active_customers) as active_customers,
               sum(new_customers) as new_customers,
               sum(returning_customers) as returning_customers,
               sum(orders) as orders, sum(net_revenue) as net_revenue
        from mart_customer_monthly
        where year_month between to_char(cast(:start as date), 'YYYY-MM')
                             and to_char(cast(:end as date), 'YYYY-MM')
          and {SEGMENT.format(col='customer_segment')}
        group by 1 order by 1
    """, f.params)


def customers_by_segment(conn: Connection, f: Filters) -> list[dict[str, Any]]:
    return _rows(conn, f"""
        with active as (
            select o.customer_id, count(*) as orders, sum(o.net_revenue) as revenue
            from fact_orders o
            where o.status <> 'cancelled' and o.order_date between :start and :end
            group by 1
        )
        select c.segment, count(*) as customers, count(a.customer_id) as active_customers,
               coalesce(sum(a.revenue), 0) as net_revenue
        from dim_customer c left join active a using (customer_id)
        where c.signup_date <= :end and {SEGMENT.format(col='c.segment')}
        group by 1 order by net_revenue desc
    """, f.params)


def cohorts(conn: Connection, f: Filters) -> list[dict[str, Any]]:
    """Cohort matrix: one row per cohort month, `months` = retention per month offset.
    Segments are combined by summing their active customers and cohort sizes."""
    cells = _rows(conn, f"""
        select cohort_month, months_since_first,
               sum(active_customers) as active_customers, sum(cohort_size) as cohort_size,
               sum(net_revenue) as net_revenue
        from mart_customer_cohorts
        where cohort_month between to_char(cast(:start as date), 'YYYY-MM')
                               and to_char(cast(:end as date), 'YYYY-MM')
          and months_since_first <= :max_offset
          and {SEGMENT.format(col='customer_segment')}
        group by 1, 2 order by 1, 2
    """, f.params | {"max_offset": MAX_COHORT_OFFSET})
    sizes = {r["cohort_month"]: r["active_customers"] for r in cells
             if r["months_since_first"] == 0}
    out: dict[str, dict[str, Any]] = {}
    for c in cells:
        size = sizes.get(c["cohort_month"]) or 0
        row = out.setdefault(c["cohort_month"], {"cohort_month": c["cohort_month"],
                                                 "cohort_size": size, "months": []})
        row["months"].append({"offset": c["months_since_first"],
                              "active_customers": c["active_customers"],
                              "retention_rate": round(c["active_customers"] / size, 4)
                              if size else 0.0,
                              "net_revenue": c["net_revenue"]})
    return list(out.values())


def cohort_rows(conn: Connection, f: Filters) -> list[dict[str, Any]]:
    """The cohort matrix as flat rows (for CSV export)."""
    return [{"cohort_month": c["cohort_month"], "cohort_size": c["cohort_size"],
             "months_since_first": m["offset"], "active_customers": m["active_customers"],
             "retention_rate": m["retention_rate"], "net_revenue": m["net_revenue"]}
            for c in cohorts(conn, f) for m in c["months"]]


def top_customers(conn: Connection, f: Filters, limit: int = 10) -> list[dict[str, Any]]:
    return _rows(conn, f"""
        select c.customer_id, c.customer_name, c.segment, c.country,
               count(*) as orders, sum(o.net_revenue) as net_revenue,
               c.cohort_month
        from fact_orders o join dim_customer c using (customer_id)
        where o.status <> 'cancelled' and o.order_date between :start and :end
          and {SEGMENT.format(col='c.segment')}
        group by 1, 2, 3, 4, 7
        order by net_revenue desc, c.customer_id
        limit :limit
    """, f.params | {"limit": limit})


def customer_dashboard(conn: Connection, f: Filters) -> dict[str, Any]:
    kpis = customer_kpis(conn, f)
    return {
        "filters": _filters_out(f),
        "has_data": kpis["total_customers"] > 0,
        "kpis": kpis,
        "previous": customer_kpis(conn, f.previous()),
        "monthly": customers_monthly(conn, f),
        "by_segment": customers_by_segment(conn, f),
        "cohorts": cohorts(conn, f),
        "top_customers": top_customers(conn, f),
    }


def _filters_out(f: Filters) -> dict[str, Any]:
    return {"start": f.start.isoformat(), "end": f.end.isoformat(),
            "segment": f.segment, "grain": f.grain}


# ------------------------------------------------------------------------ exports
# Report name -> (function, description). Column names: docs/data-dictionary.md.
REPORTS = {
    "sales_by_period": (sales_series, "Orders and revenue per period (grain)"),
    "sales_kpis": (lambda c, f: [sales_kpis(c, f)], "Sales KPIs for the period"),
    "top_products": (lambda c, f: top_products(c, f, limit=1000), "Revenue per product"),
    "sales_by_category": (sales_by_category, "Item revenue per category"),
    "orders_by_status": (orders_by_status, "Orders per status"),
    "customer_kpis": (lambda c, f: [customer_kpis(c, f)], "Customer KPIs for the period"),
    "customers_monthly": (customers_monthly, "Active / new / returning customers per month"),
    "customers_by_segment": (customers_by_segment, "Customers and revenue per segment"),
    "cohorts": (cohort_rows, "Retention per cohort month and month offset"),
    "top_customers": (lambda c, f: top_customers(c, f, limit=1000), "Revenue per customer"),
}
