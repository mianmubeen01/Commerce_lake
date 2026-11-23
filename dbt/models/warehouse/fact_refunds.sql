-- One row per refund.
select
    refund_id,
    order_id,
    {{ date_key("(refunded_at at time zone 'UTC')::date") }} as date_key,
    (refunded_at at time zone 'UTC')::date   as refund_date,
    refunded_at,
    refund_amount,
    reason,
    status
from {{ ref('stg_refunds') }}
