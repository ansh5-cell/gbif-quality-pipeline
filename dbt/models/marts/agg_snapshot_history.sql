-- One row per snapshot applied: what changed and how much was re-checked.
select
    *,
    round(100.0 * rechecked_records / nullif(records, 0), 2) as rechecked_share
from {{ ref('stg_snapshots') }}
