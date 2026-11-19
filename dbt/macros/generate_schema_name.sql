{#
  By default dbt names custom schemas "<target schema>_<custom>", e.g. "public_staging".
  We want the exact schemas created by our database setup: staging, warehouse.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ custom_schema_name | trim if custom_schema_name else target.schema }}
{%- endmacro %}
