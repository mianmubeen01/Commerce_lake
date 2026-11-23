# Metric definitions

Defined once in SQL: `dbt/models/warehouse/fact_orders.sql`, `dbt/models/marts/*.sql`,
`src/commercelake/analytics/queries.py`. dbt tests prove the marts equal the facts
(`assert_mart_sales_matches_fact_orders`). All dates are **order dates in UTC**; money is EUR.

## Orders and revenue (Sales dashboard, UC-11)

| Metric | Rule |
|---|---|
| Revenue order | status `completed` or `processing` (pending and cancelled bring no money) |
| Total orders | every order placed in the period, any status |
| Gross revenue | sum of item lines (`quantity × unit_price`) of revenue orders |
| Discounts | order discounts of revenue orders |
| Refunds | **completed** refunds of revenue orders, counted on the **order's** date |
| Net revenue | gross revenue − discounts − refunds (= `sum(fact_orders.net_revenue)`) |
| Average order value | net revenue ÷ revenue orders |
| Revenue by product / category | item lines of revenue orders, **before** order-level discounts and refunds (they belong to the whole order) |
| Revenue by period | net revenue grouped by day, ISO week (Monday) or month of the order date |
| vs prior period | same KPI for the period of equal length just before |

Finance view by refund date: `warehouse.fact_refunds.refund_date`.

## Customers (Customer analytics, UC-12)

Customer metrics count **non-cancelled orders** only.

| Metric | Rule |
|---|---|
| Total customers | customers who signed up on or before the period end |
| Active customers | customers with ≥ 1 non-cancelled order in the period |
| New customers | customers whose **first** non-cancelled order is in the period |
| Returning customers | active customers whose first order is **before** the period (new + returning = active) |
| Repeat purchase rate | active customers with ≥ 2 non-cancelled orders up to the period end ÷ active customers |
| Customer revenue | net revenue of the period's orders; per buyer = ÷ active customers |
| Cohort | calendar month (UTC) of the customer's first non-cancelled order |
| Retention (month N) | customers of a cohort with an order N months after the cohort month ÷ cohort size (month 0 = 100%, tested) |

## Data quality

| Metric | Rule |
|---|---|
| Valid rate | (checked − quarantined) ÷ checked, over successful validation runs |
| Failed validation | more than 10% of a run's records invalid (runs of ≥ 50 rows): the source is probably broken |
| Freshness | age of the newest successfully **validated** load; `stale` after the threshold (default 24 h) |
