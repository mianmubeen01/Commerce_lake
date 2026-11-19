with valid as (
    {{ valid_raw('customers') }}
),

typed as (
    select
        payload ->> 'customer_id'                as customer_id,
        payload ->> 'name'                       as customer_name,
        nullif(payload ->> 'email', '')          as email,
        payload ->> 'segment'                    as segment,
        payload ->> 'country'                    as country,
        nullif(payload ->> 'city', '')           as city,
        (payload ->> 'created_at')::timestamptz  as created_at,
        (payload ->> 'updated_at')::timestamptz  as updated_at,
        source_name,
        raw_id,
        ingested_at
    from valid
),

ranked as (
    select
        *,
        row_number() over (partition by customer_id order by updated_at desc, raw_id desc)
            as version_rank
    from typed
)

select customer_id, customer_name, email, segment, country, city, created_at, updated_at,
       source_name, raw_id, ingested_at
from ranked
where version_rank = 1
