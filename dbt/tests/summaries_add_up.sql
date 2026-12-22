-- Every summary splits the same records: each must add up to the total.
with total as (select records from {{ ref('agg_overall_quality') }})
select 'species' as summary, sum(records) as records from {{ ref('agg_species_quality') }}
having sum(records) <> (select records from total)
union all
select 'datasets', sum(records) from {{ ref('agg_dataset_quality') }}
having sum(records) <> (select records from total)
union all
select 'classes', sum(records) from {{ ref('agg_class_quality') }}
having sum(records) <> (select records from total)
union all
select 'countries', sum(records) from {{ ref('agg_country_quality') }}
having sum(records) <> (select records from total)
