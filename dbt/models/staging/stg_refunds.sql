with valid as (
    {{ valid_raw('refunds') }}
),

typed as (
    select
        payload ->> 'refund_id'                         as refund_id,
        payload ->> 'order_id'                          as order_id,
        (payload ->> 'refund_amount')::numeric(12, 2)   as refund_amount,
        payload ->> 'reason'                            as reason,
        payload ->> 'status'                            as status,
        (payload ->> 'refund_date')::timestamptz        as refunded_at,
        (payload ->> 'updated_at')::timestamptz         as updated_at,
        source_name,
        raw_id,
        ingested_at
    from valid
),

ranked as (
    select
        *,
        row_number() over (partition by refund_id order by updated_at desc, raw_id desc)
            as version_rank
    from typed
)

select refund_id, order_id, refund_amount, reason, status, refunded_at, updated_at,
       source_name, raw_id, ingested_at
from ranked
where version_rank = 1
