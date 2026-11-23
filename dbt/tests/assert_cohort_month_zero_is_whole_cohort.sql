-- Cohort rule check: in month 0 every customer of a cohort is active (that is
-- where their first order is), so retention is exactly 100%.
select cohort_month, customer_segment, active_customers, cohort_size
from {{ ref('mart_customer_cohorts') }}
where months_since_first = 0 and active_customers <> cohort_size
