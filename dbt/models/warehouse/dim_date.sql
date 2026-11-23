-- One row per calendar day. Facts join to it on a date column, so dashboards
-- can group by month, quarter, weekday... without date maths in every chart.
select
    {{ date_key('d') }}                    as date_key,
    d::date                                as date_day,
    d::date                                as date,          -- spec name (§7.2)
    extract(year from d)::int              as year,
    extract(quarter from d)::int           as quarter,
    extract(month from d)::int             as month,
    to_char(d, 'YYYY-MM')                  as year_month,
    to_char(d, 'YYYY-"Q"Q')                as year_quarter,
    to_char(d, 'FMMonth')                  as month_name,
    extract(isodow from d)::int            as day_of_week,
    to_char(d, 'FMDay')                    as day_name,
    extract(isodow from d) in (6, 7)       as is_weekend
from generate_series(
    '{{ var("calendar_start") }}'::date,
    '{{ var("calendar_end") }}'::date,
    interval '1 day'
) as d
