-- Retention by cohort (UC-12 "customer cohort").
--
-- Cohort rule (docs/metrics.md): a customer's cohort is the calendar month (UTC) of
-- their FIRST non-cancelled order. months_since_first = 0 is that month itself.
-- A customer is "active" in a month when they placed a non-cancelled order in it.
-- retention_rate = active customers / cohort size. Grain: cohort x segment x month offset.
with activity as (
    select distinct
        c.cohort_month,
        c.segment,
        f.customer_id,
        (extract(year from f.order_date) * 12 + extract(month from f.order_date))::int
          - (extract(year from c.first_order_date) * 12
             + extract(month from c.first_order_date))::int    as months_since_first
    from {{ ref('fact_orders') }} as f
    join {{ ref('dim_customer') }} as c using (customer_id)
    where f.status <> 'cancelled'
),

sizes as (
    select cohort_month, segment, count(*) as cohort_size
    from {{ ref('dim_customer') }}
    where cohort_month is not null
    group by 1, 2
),

revenue as (
    select
        c.cohort_month,
        c.segment,
        (extract(year from f.order_date) * 12 + extract(month from f.order_date))::int
          - (extract(year from c.first_order_date) * 12
             + extract(month from c.first_order_date))::int    as months_since_first,
        sum(f.net_revenue)                                     as net_revenue
    from {{ ref('fact_orders') }} as f
    join {{ ref('dim_customer') }} as c using (customer_id)
    where f.status <> 'cancelled'
    group by 1, 2, 3
)

select
    a.cohort_month,
    a.segment                                                 as customer_segment,
    a.months_since_first,
    s.cohort_size,
    count(*)                                                  as active_customers,
    round(count(*)::numeric / s.cohort_size, 4)               as retention_rate,
    coalesce(r.net_revenue, 0)::numeric(14, 2)                as net_revenue
from activity as a
join sizes as s using (cohort_month, segment)
left join revenue as r using (cohort_month, segment, months_since_first)
group by a.cohort_month, a.segment, a.months_since_first, s.cohort_size, r.net_revenue
