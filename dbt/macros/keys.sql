{#
  Surrogate keys (spec §7.2: customer_key, product_key, date_key).

  Deterministic on purpose: the same business key always gives the same surrogate
  key, in every rebuild. Dashboards, exports and bookmarks keep working after a
  rebuild, and the same input always gives the same output (UC-07).
    entity_key('c.customer_id')  -> md5 text of the business key
    date_key('f.order_date')     -> integer YYYYMMDD (20261031), NULL stays NULL
#}
{% macro entity_key(column) -%}
    md5({{ column }})
{%- endmacro %}

{% macro date_key(column) -%}
    (to_char({{ column }}, 'YYYYMMDD'))::int
{%- endmacro %}
