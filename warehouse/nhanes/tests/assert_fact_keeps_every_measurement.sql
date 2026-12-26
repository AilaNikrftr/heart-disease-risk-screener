-- The surrogate-key lookups in fact_measurement are inner joins. Every non-null
-- silver value must still be there, measure by measure.
with expected as (
    select 'systolic_bp' as measure_code, count(systolic_mm_hg) as n from {{ ref('silver_bp_readings') }}
    union all
    select 'diastolic_bp', count(diastolic_mm_hg) from {{ ref('silver_bp_readings') }}
    union all
    select 'bmi', count(bmi) from {{ ref('silver_body_measures') }}
    union all
    select 'total_cholesterol', count(total_cholesterol_mg_dl) from {{ ref('silver_lab_results') }}
    union all
    select 'hdl_cholesterol', count(hdl_cholesterol_mg_dl) from {{ ref('silver_lab_results') }}
),

actual as (
    select m.measure_code, count(*) as n
    from {{ ref('fact_measurement') }} as f
    join {{ ref('dim_measure') }} as m on m.measure_key = f.measure_key
    group by m.measure_code
)

select e.measure_code, e.n as expected_rows, coalesce(a.n, 0) as fact_rows
from expected as e
left join actual as a on a.measure_code = e.measure_code
where e.n != coalesce(a.n, 0)
