-- One row per product per weekly snapshot: stock levels over time.
select
    product_id,
    snapshot_date,
    available_quantity
from {{ ref('stg_inventory') }}
