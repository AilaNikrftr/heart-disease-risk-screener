-- Where each adult's average systolic pressure sits among people of the same
-- age band and sex.
with adults as (
    select
        f.seqn,
        f.systolic_bp,
        case
            when f.age < 40 then '20-39'
            when f.age < 60 then '40-59'
            when f.age < 80 then '60-79'
            else '80+'
        end as age_band,
        case when f.sex_male = 1 then 'male' else 'female' end as sex
    from {{ ref('gold_adult_features') }} as f
    where f.systolic_bp is not null
)

select
    seqn,
    age_band,
    sex,
    systolic_bp,
    percent_rank() over band as systolic_percent_rank,
    ntile(4) over band as systolic_quartile,
    systolic_bp - median(systolic_bp) over (partition by age_band, sex) as diff_from_band_median
from adults
window band as (partition by age_band, sex order by systolic_bp)
