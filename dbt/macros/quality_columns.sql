{#- The pass / warn / reject counts and rates every summary shares. -#}
{% macro quality_columns(verdict='verdict') %}
    count(*) as records,
    count(*) filter (where {{ verdict }} = 'pass')   as passed,
    count(*) filter (where {{ verdict }} = 'warn')   as warned,
    count(*) filter (where {{ verdict }} = 'reject') as rejected,
    round(100.0 * count(*) filter (where {{ verdict }} = 'pass') / count(*), 2)    as pass_rate,
    round(100.0 * count(*) filter (where {{ verdict }} <> 'reject') / count(*), 2) as usable_rate
{% endmacro %}
