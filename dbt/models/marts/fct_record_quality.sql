{{
  config(
    materialized='incremental',
    unique_key='gbif_record_key',
    incremental_strategy='delete+insert',
    post_hook=[
      "delete from {{ this }} where gbif_record_key not in (select gbif_record_key from {{ source('state', 'records') }})"
    ]
  )
}}
-- One row per current record: its verdict plus the fields to slice it by.
--
-- Incremental, like Stage 9: a run only takes in the records the state
-- database re-checked since this table was last built (their snapshot was
-- applied later), replaces them (delete+insert on gbif_record_key), and the
-- post-hook deletes records GBIF removed. A full rebuild gives the same
-- table: `dbt build --full-refresh`.

with applied as (
    -- When each snapshot key was last applied (a key can be applied twice).
    select snapshot_key, max(applied_at) as applied_at
    from {{ ref('stg_snapshots') }}
    group by 1
)

select
    v.gbif_record_key,
    v.species_key,
    v.dataset_key,
    o.publisher_key,
    o.country_code,
    o.event_year,
    o.basis_of_record,
    o.occurrence_status,
    o.establishment_means,
    v.verdict,
    v.verdict <> 'reject' as is_usable,
    v.rules_failed,
    v.rules_failed_count,
    v.checked_in_snapshot,
    a.applied_at as checked_at
from {{ ref('stg_verdicts') }} v
join {{ ref('stg_occurrences') }} o using (gbif_record_key)
join applied a on a.snapshot_key = v.checked_in_snapshot

{% if is_incremental() %}
where a.applied_at > (select max(checked_at) from {{ this }})
{% endif %}
