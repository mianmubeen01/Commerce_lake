-- Business rule: refunds never push an order's revenue below zero.
select order_id, net_revenue
from {{ ref('fact_orders') }}
where net_revenue < 0
