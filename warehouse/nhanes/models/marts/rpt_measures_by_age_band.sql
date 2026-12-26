-- A typical star-join query, shaped for a dashboard: each measure's mean and
-- median by age band, sex and heart disease answer, over adults only.
-- Blood pressure readings are averaged per participant first, so someone with
-- four readings doesn't count four times.
with per_participant as (
    select
        f.participant_key,
        f.measure_key,
        avg(f.value) as value
    from {{ ref('fact_measurement') }} as f
    group by f.participant_key, f.measure_key
)

select
    m.measure_name,
    m.unit,
    p.age_band,
    p.sex,
    p.heart_disease,
    count(*) as participants,
    avg(pp.value) as mean_value,
    quantile_cont(pp.value, 0.5) as median_value
from per_participant as pp
join {{ ref('dim_participant') }} as p on p.participant_key = pp.participant_key
join {{ ref('dim_measure') }} as m on m.measure_key = pp.measure_key
where p.is_adult
group by m.measure_name, m.unit, p.age_band, p.sex, p.heart_disease
