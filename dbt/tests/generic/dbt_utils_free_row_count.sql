{#- Row count equals `expected` (written here so no extra dbt package is needed). -#}
{% test dbt_utils_free_row_count(model, expected) %}
select count(*) as rows from {{ model }} having count(*) <> {{ expected }}
{% endtest %}
