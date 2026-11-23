-- Every active customer of a month is either new or returning, never both or neither.
select year_month, customer_segment
from {{ ref('mart_customer_monthly') }}
where new_customers + returning_customers <> active_customers
