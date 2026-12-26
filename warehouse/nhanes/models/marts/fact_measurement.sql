-- Fact table. Grain: one row per participant, per measure, per reading.
-- Blood pressure has up to 4 readings; the other measures have one.
-- reading_no is a degenerate dimension. Missing values are not stored.
with measurements as (
    select seqn, 'systolic_bp' as measure_code, reading_no, systolic_mm_hg as value
    from {{ ref('silver_bp_readings') }}
    union all
    select seqn, 'diastolic_bp', reading_no, diastolic_mm_hg
    from {{ ref('silver_bp_readings') }}
    union all
    select seqn, 'bmi', 1, bmi
    from {{ ref('silver_body_measures') }}
    union all
    select seqn, 'total_cholesterol', 1, total_cholesterol_mg_dl
    from {{ ref('silver_lab_results') }}
    union all
    select seqn, 'hdl_cholesterol', 1, hdl_cholesterol_mg_dl
    from {{ ref('silver_lab_results') }}
)

select
    p.participant_key,
    m.measure_key,
    r.reading_no,
    r.value
from measurements as r
-- Inner joins look up the surrogate keys. A test checks that no measurement
-- is lost here (every SEQN in a measurement file is in the participant file).
join {{ ref('dim_participant') }} as p on p.seqn = r.seqn
join {{ ref('dim_measure') }} as m on m.measure_code = r.measure_code
where r.value is not null
