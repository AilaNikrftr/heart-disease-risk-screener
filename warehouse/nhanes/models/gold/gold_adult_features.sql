-- The model's training table: one row per labelled adult (20+), with the
-- same features and label as backend/ml/features.py. The reconciliation test
-- (warehouse/tests) checks the two agree row for row.
with bp as (
    -- The model averages readings 1-3; reading 4 is only taken when one of
    -- the first three failed, so it is left out here too.
    select
        seqn,
        avg(systolic_mm_hg) as systolic_bp,
        avg(diastolic_mm_hg) as diastolic_bp
    from {{ ref('silver_bp_readings') }}
    where reading_no <= 3
    group by seqn
)

select
    p.seqn,
    p.age_years as age,
    case when p.sex = 'male' then 1.0 else 0.0 end as sex_male,
    b.bmi,
    bp.systolic_bp,
    bp.diastolic_bp,
    l.total_cholesterol_mg_dl as total_cholesterol,
    l.hdl_cholesterol_mg_dl as hdl_cholesterol,
    cast(h.current_smoker as double) as current_smoker,
    cast(h.diabetes as double) as diabetes,
    greatest(h.told_coronary_heart_disease, h.told_angina, h.told_heart_attack) as chd
from {{ ref('silver_participants') }} as p
join {{ ref('silver_health_history') }} as h on h.seqn = p.seqn
left join {{ ref('silver_body_measures') }} as b on b.seqn = p.seqn
left join bp on bp.seqn = p.seqn
left join {{ ref('silver_lab_results') }} as l on l.seqn = p.seqn
where p.is_adult
  -- Only adults who answered all three heart disease questions can be labelled.
  and h.told_coronary_heart_disease is not null
  and h.told_angina is not null
  and h.told_heart_attack is not null
