-- One row per product, with its stock from the newest inventory snapshot.
with latest_stock as (
    select distinct on (product_id)
        product_id,
        available_quantity,
        snapshot_date
    from {{ ref('stg_inventory') }}
    order by product_id, snapshot_date desc
)

select
    {{ entity_key('p.product_id') }}  as product_key,
    p.product_id,
    p.product_name,
    p.category,
    p.brand,
    p.price                       as current_price,
    p.created_at,
    s.available_quantity          as stock_on_hand,
    s.snapshot_date               as stock_as_of
from {{ ref('stg_products') }} as p
left join latest_stock as s using (product_id)
