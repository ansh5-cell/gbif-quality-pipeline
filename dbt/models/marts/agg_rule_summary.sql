-- One row per rule, including rules that found nothing (from the seed).
with hits as (
    select rule_id, count(*) as records, count(distinct species_key) as species
    from {{ ref('stg_rule_failures') }}
    group by 1
)

select
    r.rule_id, r.severity, r.category, r.why,
    coalesce(h.records, 0) as records,
    coalesce(h.species, 0) as species,
    round(100.0 * coalesce(h.records, 0) / (select count(*) from {{ ref('fct_record_quality') }}), 2) as share_of_records
from {{ ref('rules') }} r
left join hits h using (rule_id)
