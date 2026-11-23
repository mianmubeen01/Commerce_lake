-- One row per customer, with their order history summed up.
-- "Type 1" dimension: it always shows the customer's CURRENT details.
-- Customer metrics count NON-CANCELLED orders only (docs/metrics.md).
with order_stats as (
    select
        customer_id,
        min(ordered_at)  as first_order_at,
        max(ordered_at)  as last_order_at,
        count(*)         as order_count
    from {{ ref('stg_orders') }}
    where status <> 'cancelled'
    group by customer_id
)

select
    {{ entity_key('c.customer_id') }}              as customer_key,
    c.customer_id,
    c.customer_name,
    c.email,
    c.segment,
    c.segment                                      as customer_segment,   -- spec name
    c.country,
    c.city,
    concat_ws(', ', c.city, c.country)             as customer_location,  -- spec name
    c.created_at                                   as signed_up_at,
    (c.created_at at time zone 'UTC')::date        as signup_date,
    s.first_order_at,
    (s.first_order_at at time zone 'UTC')::date    as first_order_date,
    to_char(s.first_order_at at time zone 'UTC', 'YYYY-MM') as cohort_month,
    s.last_order_at,
    coalesce(s.order_count, 0)                     as order_count,
    coalesce(s.order_count, 0) > 1                 as is_repeat_customer
from {{ ref('stg_customers') }} as c
left join order_stats as s using (customer_id)
