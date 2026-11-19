-- Business rule: an order can never be refunded more than was paid for it.
select order_id, paid_amount, refunded_amount
from {{ ref('fact_orders') }}
where refunded_amount > paid_amount
