-- One row per order: THE place where order amounts and revenue are defined.
--
--   gross_amount  = sum of item lines (quantity x unit price)
--   net_amount    = gross_amount - discount_amount        (what the customer pays)
--   net_revenue   = net_amount - refunded_amount, for completed/processing orders;
--                   0 for pending and cancelled orders (no money kept)
--
-- Dates are converted in UTC on purpose, so a chart never depends on the
-- database session's time zone.
with items as (
    select
        order_id,
        count(*)          as item_lines,
        sum(quantity)     as units,
        sum(line_amount)  as gross_amount
    from {{ ref('stg_order_items') }}
    group by order_id
),

payments as (
    select
        order_id,
        coalesce(sum(amount) filter (where status = 'succeeded'), 0)  as paid_amount,
        count(*) filter (where status = 'failed')                      as failed_payments
    from {{ ref('stg_payments') }}
    group by order_id
),

refunds as (
    select order_id, sum(refund_amount) as refunded_amount
    from {{ ref('stg_refunds') }}
    where status = 'completed'
    group by order_id
),

orders as (
    select
        o.order_id,
        {{ entity_key('o.customer_id') }}                             as customer_key,
        {{ date_key("(o.ordered_at at time zone 'UTC')::date") }}     as date_key,
        o.customer_id,
        (o.ordered_at at time zone 'UTC')::date                       as order_date,
        o.ordered_at,
        o.status,
        o.currency,
        coalesce(i.item_lines, 0)                                     as item_lines,
        coalesce(i.units, 0)                                          as units,
        coalesce(i.gross_amount, 0)::numeric(12, 2)                   as gross_amount,
        o.discount_amount,
        (coalesce(i.gross_amount, 0) - o.discount_amount)::numeric(12, 2) as net_amount,
        coalesce(p.paid_amount, 0)::numeric(12, 2)                    as paid_amount,
        coalesce(p.failed_payments, 0)                                as failed_payments,
        coalesce(r.refunded_amount, 0)::numeric(12, 2)                as refunded_amount
    from {{ ref('stg_orders') }} as o
    left join items    as i using (order_id)
    left join payments as p using (order_id)
    left join refunds  as r using (order_id)
)

select
    *,
    status                                                               as order_status,
    gross_amount                                                         as gross_revenue,
    case when status in ('completed', 'processing')
         then net_amount - refunded_amount
         else 0
    end::numeric(12, 2)                                                   as net_revenue,
    row_number() over (partition by customer_id order by ordered_at, order_id)
                                                                          as customer_order_number,
    row_number() over (partition by customer_id order by ordered_at, order_id) = 1
                                                                          as is_first_order
from orders
