-- One row per species in the current snapshot.
-- GBIF's backbone gives ray-finned fishes (sturgeon, eels...) no class, so
-- `class_group` falls back to the order: "(Acipenseriformes)".
with taxonomy as (
    select
        species_key,
        any_value(species_name) as species_name,
        any_value(phylum)       as phylum,
        any_value(class_name)   as class_name,
        any_value(order_name)   as order_name,
        any_value(family_name)  as family_name,
        any_value(genus_name)   as genus_name,
        count(*)                as records
    from {{ ref('stg_occurrences') }}
    group by 1
)

select
    t.species_key,
    t.species_name,
    t.phylum,
    t.class_name,
    t.order_name,
    t.family_name,
    t.genus_name,
    coalesce(t.class_name, '(' || t.order_name || ')', '(unknown)') as class_group,
    coalesce(c.habitat, 'unknown') as habitat,
    coalesce(c.has_reviewed_native_range, false) as has_reviewed_native_range,
    t.records
from taxonomy t
left join {{ ref('stg_species_context') }} c using (species_key)
