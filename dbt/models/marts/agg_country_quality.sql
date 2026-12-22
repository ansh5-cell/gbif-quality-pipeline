select coalesce(country_code, '(none given)') as country_code,
       count(distinct species_key) as species, {{ quality_columns() }}
from {{ ref('fct_record_quality') }}
group by 1
