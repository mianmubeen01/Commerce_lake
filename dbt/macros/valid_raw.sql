{#
  All VALID raw rows of one dataset, with the name of the source they came from.

  The same rule as is_valid_clause() in pipelines/validate.py:
  a raw row is valid when its ingestion run has a SUCCESSFUL validation
  and the row is NOT in quarantine. Raw rows are never changed.
#}
{% macro valid_raw(dataset) %}
    select
        r.id          as raw_id,
        r.payload,
        r.ingested_at,
        s.name        as source_name
    from {{ source('raw', dataset) }} as r
    join {{ source('meta', 'sources') }} as s on s.id = r.source_id
    where exists (
            select 1 from {{ source('meta', 'validation_runs') }} as v
            where v.ingest_run_id = r.run_id and v.status = 'success'
          )
      and not exists (
            select 1 from {{ source('quarantine', 'records') }} as q
            where q.dataset = '{{ dataset }}' and q.raw_id = r.id
          )
{% endmacro %}
