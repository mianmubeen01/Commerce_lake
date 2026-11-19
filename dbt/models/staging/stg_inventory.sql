-- One row per product per snapshot date (incremental loads re-read the latest
-- snapshot, so the same product + date can be in raw more than once).
with valid as (
    {{ valid_raw('inventory') }}
),

typed as (
    select
        payload ->> 'product_id'                  as product_id,
        (payload ->> 'snapshot_date')::date       as snapshot_date,
        (payload ->> 'available_quantity')::int   as available_quantity,
        source_name,
        raw_id,
        ingested_at
    from valid
),

ranked as (
    select
        *,
        row_number() over (partition by product_id, snapshot_date order by raw_id desc)
            as version_rank
    from typed
)

select product_id, snapshot_date, available_quantity, source_name, raw_id, ingested_at
from ranked
where version_rank = 1
