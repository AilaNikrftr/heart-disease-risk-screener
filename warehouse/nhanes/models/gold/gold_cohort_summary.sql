-- Heart disease prevalence by age band and sex, with each group's share of
-- the cohort and a running total across age bands.
with adults as (
    select
        case
            when age < 40 then '20-39'
            when age < 60 then '40-59'
            when age < 80 then '60-79'
            else '80+'
        end as age_band,
        case when sex_male = 1 then 'male' else 'female' end as sex,
        chd,
        systolic_bp
    from {{ ref('gold_adult_features') }}
),

grouped as (
    select
        age_band,
        sex,
        count(*) as adults,
        sum(chd) as chd_cases,
        avg(chd) as chd_prevalence,
        quantile_cont(systolic_bp, 0.5) as median_systolic_bp
    from adults
    group by age_band, sex
)

select
    *,
    adults / sum(adults) over () as share_of_cohort,
    sum(adults) over (
        partition by sex order by age_band rows between unbounded preceding and current row
    ) as running_adults_by_sex,
    rank() over (partition by sex order by chd_prevalence desc) as prevalence_rank_within_sex,
    chd_prevalence - lag(chd_prevalence) over (partition by sex order by age_band) as prevalence_change_from_younger_band
from grouped
