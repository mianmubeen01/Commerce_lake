-- One row per payment attempt (failed attempts included: useful for finance).
select
    payment_id,
    order_id,
    {{ date_key("(paid_at at time zone 'UTC')::date") }} as date_key,
    (paid_at at time zone 'UTC')::date   as payment_date,
    paid_at,
    amount,
    amount                               as payment_amount,   -- spec name (§7.2)
    method,
    status,
    status                               as payment_status    -- spec name (§7.2)
from {{ ref('stg_payments') }}
