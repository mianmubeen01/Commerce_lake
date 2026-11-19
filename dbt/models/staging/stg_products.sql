-- One row per product: valid rows only, latest version, real types.
with valid as (
    {{ valid_raw('products') }}
),

typed as (
    select
        payload ->> 'product_id'                 as product_id,
        payload ->> 'name'                       as product_name,
        payload ->> 'category'                   as category,
        payload ->> 'brand'                      as brand,
        (payload ->> 'price')::numeric(12, 2)    as price,
        (payload ->> 'created_at')::timestamptz  as created_at,
        (payload ->> 'updated_at')::timestamptz  as updated_at,
        source_name,
        raw_id,
        ingested_at
    from valid
),

ranked as (
    select
        *,
        row_number() over (partition by product_id order by updated_at desc, raw_id desc)
            as version_rank
    from typed
)

select product_id, product_name, category, brand, price, created_at, updated_at,
       source_name, raw_id, ingested_at
from ranked
where version_rank = 1
