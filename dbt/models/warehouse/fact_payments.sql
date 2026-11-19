-- One row per payment attempt (failed attempts included: useful for finance).
select
    payment_id,
    order_id,
    (paid_at at time zone 'UTC')::date   as payment_date,
    paid_at,
    amount,
    method,
    status
from {{ ref('stg_payments') }}
