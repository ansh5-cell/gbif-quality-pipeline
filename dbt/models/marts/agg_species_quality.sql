-- One row per species: how usable its records are, and what most often fails.
with by_species as (
    select species_key, {{ quality_columns() }}
    from {{ ref('fct_record_quality') }}
    group by 1
),

top_rule as (
    select species_key, rule_id as most_common_rule, count(*) as most_common_rule_records
    from {{ ref('stg_rule_failures') }}
    group by species_key, rule_id
    qualify row_number() over (partition by species_key order by count(*) desc, rule_id) = 1
)

select
    d.species_name, d.class_group, d.habitat, b.*,
    t.most_common_rule, coalesce(t.most_common_rule_records, 0) as most_common_rule_records
from by_species b
join {{ ref('dim_species') }} d using (species_key)
left join top_rule t using (species_key)
