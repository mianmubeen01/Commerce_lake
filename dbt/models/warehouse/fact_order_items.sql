-- One row per order line: for "what sells" charts (by product, category, brand).
select
    i.order_item_id,
    i.order_id,
    i.product_id,
    o.customer_id,
    (o.ordered_at at time zone 'UTC')::date   as order_date,
    o.status                                  as order_status,
    i.quantity,
    i.unit_price,
    i.line_amount
from {{ ref('stg_order_items') }} as i
join {{ ref('stg_orders') }} as o using (order_id)
