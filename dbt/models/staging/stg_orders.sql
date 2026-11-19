-- Orders change over time (payment, refund). Raw keeps every version;
-- here only the LATEST version of each order is kept.
with valid as (
    {{ valid_raw('orders') }}
),

typed as (
    select
        payload ->> 'order_id'                          as order_id,
        payload ->> 'customer_id'                       as customer_id,
        (payload ->> 'order_date')::timestamptz         as ordered_at,
        payload ->> 'status'                            as status,
        payload ->> 'currency'                          as currency,
        (payload ->> 'discount_amount')::numeric(12, 2) as discount_amount,
        (payload ->> 'updated_at')::timestamptz         as updated_at,
        source_name,
        raw_id,
        ingested_at
    from valid
),

ranked as (
    select
        *,
        row_number() over (partition by order_id order by updated_at desc, raw_id desc)
            as version_rank
    from typed
)

select order_id, customer_id, ordered_at, status, currency, discount_amount, updated_at,
       source_name, raw_id, ingested_at
from ranked
where version_rank = 1
