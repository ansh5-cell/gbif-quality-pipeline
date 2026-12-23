select
    gbif_record_key,
    species_key,
    dataset_key,
    verdict,
    rules_failed,
    len(rules_failed) as rules_failed_count,
    checked_in as checked_in_snapshot
from {{ source('state', 'verdicts') }}
