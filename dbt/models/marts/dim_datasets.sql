-- One row per dataset in the current snapshot, named from GBIF's dataset API
-- (seed dataset_titles, built by scripts/stage10_build_seeds.py).
select
    o.dataset_key,
    coalesce(t.title, o.dataset_key) as title,
    any_value(o.publisher_key) as publisher_key,
    count(*) as records,
    count(distinct o.species_key) as species
from {{ ref('stg_occurrences') }} o
left join {{ ref('dataset_titles') }} t using (dataset_key)
group by o.dataset_key, t.title
