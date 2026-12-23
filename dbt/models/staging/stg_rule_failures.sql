-- One row per (record, rule it broke).
select
    gbif_record_key,
    species_key,
    dataset_key,
    verdict,
    unnest(rules_failed) as rule_id
from {{ source('state', 'verdicts') }}
where len(rules_failed) > 0
