-- The promise every stage keeps: no record lost, none counted twice.
-- fact rows = records the state tracks = records in the snapshot,
-- and clean + rejected = all, quarantine = warned + rejected.
with counts as (
    select
        (select count(*) from {{ ref('fct_record_quality') }}) as fact_rows,
        (select count(*) from {{ source('state', 'records') }}) as state_records,
        (select count(*) from {{ ref('stg_occurrences') }}) as snapshot_records,
        (select count(*) from {{ source('state', 'clean') }}) as clean_rows,
        (select count(*) from {{ source('state', 'quarantine') }}) as quarantine_rows,
        (select count(*) filter (where verdict = 'reject') from {{ ref('fct_record_quality') }}) as rejected,
        (select count(*) filter (where verdict = 'warn') from {{ ref('fct_record_quality') }}) as warned
)
select * from counts
where fact_rows <> state_records
   or fact_rows <> snapshot_records
   or clean_rows + rejected <> fact_rows
   or quarantine_rows <> warned + rejected
