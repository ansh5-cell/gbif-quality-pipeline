-- One row per dataset. At this scale one dataset can decide the headline
-- number (a kelp survey is 38% of all records), so this is worth a table.
select
    d.title, d.publisher_key, d.species,
    b.*,
    round(100.0 * b.records / sum(b.records) over (), 2) as share_of_all_records
from (
    select dataset_key, {{ quality_columns() }}
    from {{ ref('fct_record_quality') }}
    group by 1
) b
join {{ ref('dim_datasets') }} d using (dataset_key)
