select
    download_key as snapshot_key,
    applied_at,
    ruleset,
    full_recheck,
    records,
    new as new_records,
    changed as changed_records,
    removed as removed_records,
    unchanged as unchanged_records,
    rechecked as rechecked_records,
    seconds,
    download_key like '%-sim%' as is_simulated
from {{ source('state', 'snapshots') }}
