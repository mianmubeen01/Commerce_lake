{#
  Fails if any combination of `columns` appears more than once.
  (Like dbt_utils.unique_combination_of_columns, without an extra package to download.)
#}
{% test unique_combination(model, columns) %}
    select {{ columns | join(', ') }}, count(*) as copies
    from {{ model }}
    group by {{ columns | join(', ') }}
    having count(*) > 1
{% endtest %}
