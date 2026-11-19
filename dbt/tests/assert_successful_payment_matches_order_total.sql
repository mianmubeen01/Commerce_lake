-- Business rule: what a customer successfully paid equals the order's net amount.
-- Returns the orders that break the rule (a dbt test fails if it returns rows).
select order_id, net_amount, paid_amount
from {{ ref('fact_orders') }}
where paid_amount > 0
  and paid_amount <> net_amount
