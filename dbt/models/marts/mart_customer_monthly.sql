-- Customers per month and segment (UC-12): who bought, who was new, who came back.
--
--   active_customers     customers with at least one non-cancelled order that month
--   new_customers        active customers whose FIRST non-cancelled order is in that month
--   returning_customers  active customers who had ordered in an earlier month
--   net_revenue          revenue of those customers' orders that month
with monthly as (
    select
        to_char(f.order_date, 'YYYY-MM')       as year_month,
        f.customer_id,
        count(*)                               as orders,
        sum(f.net_revenue)                     as net_revenue
    from {{ ref('fact_orders') }} as f
    where f.status <> 'cancelled'
    group by 1, 2
)

select
    m.year_month,
    c.segment                                                   as customer_segment,
    count(*)                                                    as active_customers,
    count(*) filter (where c.cohort_month = m.year_month)       as new_customers,
    count(*) filter (where c.cohort_month < m.year_month)       as returning_customers,
    sum(m.orders)                                               as orders,
    sum(m.net_revenue)::numeric(14, 2)                          as net_revenue
from monthly as m
join {{ ref('dim_customer') }} as c using (customer_id)
group by 1, 2
