# Data model (ERD)

## Warehouse star schema (`warehouse` schema, built by dbt)

```mermaid
erDiagram
  dim_customer ||--o{ fact_orders : "customer_key"
  dim_date ||--o{ fact_orders : "date_key"
  fact_orders ||--o{ fact_order_items : "order_id"
  dim_product ||--o{ fact_order_items : "product_key"
  fact_orders ||--o{ fact_payments : "order_id"
  fact_orders ||--o{ fact_refunds : "order_id"
  dim_product ||--o{ fact_inventory_snapshot : "product_id"

  dim_customer { text customer_key PK "md5(customer_id)" text customer_id UK text segment text country text cohort_month int order_count }
  dim_product { text product_key PK "md5(product_id)" text product_id UK text product_name text category text brand numeric current_price }
  dim_date { int date_key PK "YYYYMMDD" date date_day UK int year int quarter int month }
  fact_orders { text order_id PK text customer_key FK int date_key FK text status numeric gross_amount numeric discount_amount numeric refunded_amount numeric net_revenue }
  fact_order_items { text order_item_id PK text order_id FK text product_key FK int quantity numeric unit_price numeric line_total }
  fact_payments { text payment_id PK text order_id FK date payment_date numeric amount text status }
  fact_refunds { text refund_id PK text order_id FK date refund_date numeric refund_amount text status }
  fact_inventory_snapshot { text product_id FK date snapshot_date int available_quantity }
```

Every relationship above is a **dbt test** (`relationships`), so a fact row can never point
at a missing dimension row. Surrogate keys are deterministic (same business key → same key
in every rebuild).

**Marts** (pre-aggregated for dashboards, same schema): `mart_sales_daily`,
`mart_product_sales`, `mart_customer_monthly`, `mart_customer_cohorts`.
Columns: [data-dictionary.md](data-dictionary.md).

## Platform metadata (`meta`, `raw`, `quarantine` schemas, managed by Alembic)

```mermaid
erDiagram
  sources ||--o{ pipeline_runs : runs
  sources ||--o{ checkpoints : "one per dataset"
  pipeline_runs ||--o{ pipeline_runs : "retry_of_run_id"
  pipeline_runs ||--o{ validation_runs : validated_by
  validation_runs ||--o{ quality_results : "per rule"
  validation_runs ||--o{ quarantine_records : rejects
  pipeline_runs ||--o{ raw_dataset : stores
  users ||--o{ refresh_tokens : has
  users ||--o{ audit_log : "actor / target"
  users ||--o{ alerts : acknowledges

  sources { int id PK text name UK text source_type jsonb config jsonb datasets text ingest_mode int schedule_minutes bool last_test_ok }
  pipeline_runs { bigint id PK int source_id FK text dataset text mode text status int attempt int rows_read int rows_stored text error_message text cursor_from }
  checkpoints { int source_id PK text dataset PK text cursor_value bigint run_id FK }
  validation_runs { bigint id PK bigint ingest_run_id FK text status int rows_checked int rows_valid int rows_quarantined }
  quality_results { bigint id PK bigint validation_run_id FK text rule text field int checked int failed }
  quarantine_records { bigint id PK bigint raw_id text record_key jsonb payload jsonb issues }
  raw_dataset { bigint id PK bigint run_id FK text record_key text record_hash jsonb payload }
  transform_runs { bigint id PK text status int models_built int tests_passed int tests_failed }
  alerts { bigint id PK text kind text severity text message text channel bool delivered timestamptz acknowledged_at }
  users { bigint id PK text email UK text role bool is_active }
  refresh_tokens { bigint id PK bigint user_id FK text token_hash UK text family_id }
  audit_log { bigint id PK bigint actor_user_id FK text action bigint target_user_id FK }
```

`raw_dataset` stands for the seven tables `raw.products`, `raw.customers`, `raw.orders`,
`raw.order_items`, `raw.payments`, `raw.refunds`, `raw.inventory` (identical shape).
`transform_runs` stands alone (a build covers all sources).

## Spec §7.2 names → implemented names

| Spec | Implemented |
|---|---|
| `fact_orders.order_status` / `gross_revenue` | both present (aliases of `status` / `gross_amount`) |
| `fact_order_items.line_total` | present (alias of `line_amount`) |
| `fact_payments.payment_status` / `payment_amount` | present (aliases of `status` / `amount`) |
| `dim_customer.customer_segment` / `customer_location` | present (`segment`, `city, country`) |
| `dim_date.date` | present (alias of `date_day`) |
