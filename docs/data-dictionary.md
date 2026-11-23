# Data dictionary

## Source datasets (CSV files / API endpoints)

| Dataset | Key | Fields | Incremental cursor |
|---|---|---|---|
| products | product_id | name, category, brand, price, created_at, updated_at | updated_at |
| customers | customer_id | name, email, segment (consumer/business/vip), country, city, created_at, updated_at | updated_at |
| orders | order_id | customer_id, order_date, status (pending/processing/completed/cancelled), currency, discount_amount, updated_at | updated_at |
| order_items | order_item_id | order_id, product_id, quantity, unit_price, created_at | created_at |
| payments | payment_id | order_id, amount, method, status (succeeded/failed), payment_date, updated_at | updated_at |
| refunds | refund_id | order_id, refund_amount, reason, status, refund_date, updated_at | updated_at |
| inventory | product_id + snapshot_date | available_quantity | snapshot_date |

Validation rules per field: `src/commercelake/validation/rules.py`.

## Warehouse tables (`warehouse` schema)

| Table | Grain | Main columns |
|---|---|---|
| dim_date | one calendar day | date_key (YYYYMMDD), date_day, date, year, quarter, month, year_month, year_quarter, month_name, day_of_week, day_name, is_weekend |
| dim_customer | one customer (current details) | customer_key, customer_id, customer_name, email, segment, customer_segment, country, city, customer_location, signed_up_at, signup_date, first_order_at, first_order_date, cohort_month, last_order_at, order_count, is_repeat_customer |
| dim_product | one product | product_key, product_id, product_name, category, brand, current_price, created_at, stock_on_hand, stock_as_of |
| fact_orders | one order | order_id, customer_key, date_key, customer_id, order_date, ordered_at, status, order_status, currency, item_lines, units, gross_amount, gross_revenue, discount_amount, net_amount, paid_amount, failed_payments, refunded_amount, net_revenue, customer_order_number, is_first_order |
| fact_order_items | one order line | order_item_id, order_id, product_key, product_id, customer_key, customer_id, date_key, order_date, order_status, quantity, unit_price, line_amount, line_total |
| fact_payments | one payment attempt | payment_id, order_id, date_key, payment_date, paid_at, amount, payment_amount, method, status, payment_status |
| fact_refunds | one refund | refund_id, order_id, date_key, refund_date, refunded_at, refund_amount, reason, status |
| fact_inventory_snapshot | product × snapshot date | product_id, snapshot_date, available_quantity |

## Marts (`warehouse` schema)

| Table | Grain | Columns |
|---|---|---|
| mart_sales_daily | order day × customer segment | date_day, date_key, year_month, customer_segment, orders, revenue_orders, cancelled_orders, pending_orders, units, gross_revenue, discounts, refunds, net_revenue, paid_amount, customers |
| mart_product_sales | order day × segment × product | date_day, date_key, customer_segment, product_key, product_id, product_name, category, brand, orders, units, item_revenue |
| mart_customer_monthly | month × segment | year_month, customer_segment, active_customers, new_customers, returning_customers, orders, net_revenue |
| mart_customer_cohorts | cohort month × segment × month offset | cohort_month, customer_segment, months_since_first, cohort_size, active_customers, retention_rate, net_revenue |

Staging (`staging.stg_<dataset>`): one valid row per business key (latest version), typed.

## Report exports (`GET /analytics/export/{report}.csv`)

Every export takes `start`, `end`, `segment`, `grain` (the dashboard filters). Line 1 records
the report name and filters; line 2 is the header.

| Report | Columns |
|---|---|
| sales_kpis | total_orders, revenue_orders, cancelled_orders, units, gross_revenue, discounts, refunds, net_revenue, paid_amount, average_order_value |
| sales_by_period | period, orders, revenue_orders, gross_revenue, discounts, refunds, net_revenue |
| top_products | product_id, product_name, category, brand, units, orders, item_revenue |
| sales_by_category | category, units, item_revenue |
| orders_by_status | status, orders, order_value |
| customer_kpis | total_customers, new_customers, active_customers, returning_customers, repeat_customers, customer_revenue, repeat_purchase_rate, revenue_per_customer |
| customers_monthly | year_month, active_customers, new_customers, returning_customers, orders, net_revenue |
| customers_by_segment | segment, customers, active_customers, net_revenue |
| cohorts | cohort_month, cohort_size, months_since_first, active_customers, retention_rate, net_revenue |
| top_customers | customer_id, customer_name, segment, country, orders, net_revenue, cohort_month |

Rates are fractions (0.25 = 25%). Money has 2 decimals.
