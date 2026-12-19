-- The summary must account for every adult in the model table.
select summary_adults, feature_rows
from (
    select
        (select sum(adults) from {{ ref('gold_cohort_summary') }}) as summary_adults,
        (select count(*) from {{ ref('gold_adult_features') }}) as feature_rows
)
where summary_adults != feature_rows
