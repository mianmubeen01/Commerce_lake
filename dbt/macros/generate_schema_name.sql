{#
  By default dbt names custom schemas "<target schema>_<custom>", e.g. "public_staging".
  We want the exact schemas created by our database setup: staging, warehouse.

  DBT_SCHEMA_SUFFIX: the app's transform (pipelines/transform.py) sets it to "__build",
  so dbt builds into staging__build / warehouse__build. Only when every model and test
  passed are those swapped in for the live schemas, in one transaction.
  Running dbt by hand (make dbt) without the variable builds straight into the live schemas.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ (custom_schema_name | trim if custom_schema_name else target.schema) ~ env_var('DBT_SCHEMA_SUFFIX', '') }}
{%- endmacro %}
