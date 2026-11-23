-- The Sales dashboard must show exactly the warehouse numbers (UC-11 "metrics
-- match the underlying SQL results"): every total in the mart equals fact_orders.
with mart as (
    select sum(orders) as orders, sum(net_revenue) as net_revenue,
           sum(gross_revenue - discounts - refunds) as recomputed
    from {{ ref('mart_sales_daily') }}
),
facts as (
    select count(*) as orders, sum(net_revenue) as net_revenue
    from {{ ref('fact_orders') }}
)
select *
from mart cross join facts
where mart.orders <> facts.orders
   or mart.net_revenue <> facts.net_revenue
   or mart.recomputed <> facts.net_revenue
