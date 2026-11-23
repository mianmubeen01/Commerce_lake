-- One row per order line: for "what sells" charts (by product, category, brand).
select
    i.order_item_id,
    i.order_id,
    {{ entity_key('i.product_id') }}           as product_key,
    i.product_id,
    {{ entity_key('o.customer_id') }}          as customer_key,
    o.customer_id,
    {{ date_key("(o.ordered_at at time zone 'UTC')::date") }} as date_key,
    (o.ordered_at at time zone 'UTC')::date   as order_date,
    o.status                                  as order_status,
    i.quantity,
    i.unit_price,
    i.line_amount,
    i.line_amount                             as line_total     -- spec name (§7.2)
from {{ ref('stg_order_items') }} as i
join {{ ref('stg_orders') }} as o using (order_id)
