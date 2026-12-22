select
    species_key,
    json_extract_string(context, '$.habitat') as habitat,
    json_array_length(json_extract(context, '$.native')) > 0 as has_reviewed_native_range
from {{ source('state', 'species_context') }}
