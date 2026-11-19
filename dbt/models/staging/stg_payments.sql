with valid as (
    {{ valid_raw('payments') }}
),

typed as (
    select
        payload ->> 'payment_id'                  as payment_id,
        payload ->> 'order_id'                    as order_id,
        (payload ->> 'amount')::numeric(12, 2)    as amount,
        payload ->> 'method'                      as method,
        payload ->> 'status'                      as status,
        (payload ->> 'payment_date')::timestamptz as paid_at,
        (payload ->> 'updated_at')::timestamptz   as updated_at,
        source_name,
        raw_id,
        ingested_at
    from valid
),

ranked as (
    select
        *,
        row_number() over (partition by payment_id order by updated_at desc, raw_id desc)
            as version_rank
    from typed
)

select payment_id, order_id, amount, method, status, paid_at, updated_at,
       source_name, raw_id, ingested_at
from ranked
where version_rank = 1
