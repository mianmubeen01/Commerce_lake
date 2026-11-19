with valid as (
    {{ valid_raw('order_items') }}
),

typed as (
    select
        payload ->> 'order_item_id'                  as order_item_id,
        payload ->> 'order_id'                       as order_id,
        payload ->> 'product_id'                     as product_id,
        (payload ->> 'quantity')::int                as quantity,
        (payload ->> 'unit_price')::numeric(12, 2)   as unit_price,
        (payload ->> 'created_at')::timestamptz      as created_at,
        source_name,
        raw_id,
        ingested_at
    from valid
),

ranked as (
    select
        *,
        row_number() over (partition by order_item_id order by created_at desc, raw_id desc)
            as version_rank
    from typed
)

select order_item_id, order_id, product_id, quantity, unit_price,
       (quantity * unit_price)::numeric(12, 2) as line_amount,
       created_at, source_name, raw_id, ingested_at
from ranked
where version_rank = 1
