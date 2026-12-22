select d.class_group, count(distinct f.species_key) as species, {{ quality_columns('f.verdict') }}
from {{ ref('fct_record_quality') }} f
join {{ ref('dim_species') }} d using (species_key)
group by 1
