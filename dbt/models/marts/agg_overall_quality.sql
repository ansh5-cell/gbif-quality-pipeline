-- One row: the headline numbers for the current snapshot.
select
    (select snapshot_key from {{ ref('stg_snapshots') }} order by applied_at desc limit 1) as snapshot_key,
    count(distinct species_key) as species,
    count(distinct dataset_key) as datasets,
    {{ quality_columns() }}
from {{ ref('fct_record_quality') }}
