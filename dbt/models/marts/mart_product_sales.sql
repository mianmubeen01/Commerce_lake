-- Revenue per product per day (UC-11 "revenue by product").
-- Item revenue = line totals of completed/processing orders (before order-level
-- discounts and refunds, which belong to the whole order, not to one product).
select
    i.order_date                                  as date_day,
    {{ date_key('i.order_date') }}                as date_key,
    c.segment                                     as customer_segment,
    p.product_key,
    p.product_id,
    p.product_name,
    p.category,
    p.brand,
    count(distinct i.order_id)                    as orders,
    sum(i.quantity)                               as units,
    sum(i.line_total)::numeric(14, 2)             as item_revenue
from {{ ref('fact_order_items') }} as i
join {{ ref('dim_product') }} as p using (product_id)
join {{ ref('dim_customer') }} as c using (customer_id)
where i.order_status in ('completed', 'processing')
group by 1, 2, 3, 4, 5, 6, 7, 8
