-- Sales per day and customer segment: what the Sales dashboard reads (UC-11).
--
-- Definitions (docs/metrics.md), all based on fact_orders, by ORDER date:
--   orders          every order placed (any status)
--   revenue_orders  completed + processing orders (the ones that bring money)
--   gross_revenue   item total of revenue orders
--   discounts       discounts of revenue orders
--   refunds         completed refunds of revenue orders
--   net_revenue     gross_revenue - discounts - refunds  (= sum of fact_orders.net_revenue)
--   AOV             net_revenue / revenue_orders (computed in the dashboard / API)
with orders as (
    select
        f.*,
        f.status in ('completed', 'processing') as is_revenue_order,
        c.segment
    from {{ ref('fact_orders') }} as f
    join {{ ref('dim_customer') }} as c using (customer_id)
)

select
    order_date                                                       as date_day,
    {{ date_key('order_date') }}                                     as date_key,
    to_char(order_date, 'YYYY-MM')                                   as year_month,
    segment                                                          as customer_segment,
    count(*)                                                         as orders,
    count(*) filter (where is_revenue_order)                         as revenue_orders,
    count(*) filter (where status = 'cancelled')                     as cancelled_orders,
    count(*) filter (where status = 'pending')                       as pending_orders,
    coalesce(sum(units) filter (where is_revenue_order), 0)          as units,
    coalesce(sum(gross_amount) filter (where is_revenue_order), 0)::numeric(14, 2)
                                                                     as gross_revenue,
    coalesce(sum(discount_amount) filter (where is_revenue_order), 0)::numeric(14, 2)
                                                                     as discounts,
    coalesce(sum(refunded_amount) filter (where is_revenue_order), 0)::numeric(14, 2)
                                                                     as refunds,
    sum(net_revenue)::numeric(14, 2)                                 as net_revenue,
    sum(paid_amount)::numeric(14, 2)                                 as paid_amount,
    count(distinct customer_id)                                      as customers
from orders
group by order_date, segment
