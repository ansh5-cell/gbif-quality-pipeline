-- The raw snapshot, renamed and typed. Only the fields the marts need.
select
    cast(gbifid as bigint)      as gbif_record_key,
    cast(specieskey as bigint)  as species_key,
    species                     as species_name,
    phylum,
    class                       as class_name,
    "order"                     as order_name,
    family                      as family_name,
    genus                       as genus_name,
    datasetkey                  as dataset_key,
    publishingorgkey            as publisher_key,
    countrycode                 as country_code,
    basisofrecord               as basis_of_record,
    occurrencestatus            as occurrence_status,
    establishmentmeans          as establishment_means,
    cast(year as integer)       as event_year
from {{ source('gbif', 'occurrences') }}
