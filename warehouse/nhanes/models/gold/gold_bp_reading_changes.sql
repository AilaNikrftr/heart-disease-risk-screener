-- How each blood pressure reading differs from the one before it for the
-- same participant. The first reading is often higher (the "white coat"
-- effect), which is why the model averages several.
select
    seqn,
    reading_no,
    systolic_mm_hg,
    lag(systolic_mm_hg) over w as previous_systolic_mm_hg,
    systolic_mm_hg - lag(systolic_mm_hg) over w as change_from_previous,
    systolic_mm_hg - first_value(systolic_mm_hg ignore nulls) over (
        w rows between unbounded preceding and unbounded following
    ) as change_from_first,
    count(systolic_mm_hg) over (partition by seqn) as valid_systolic_readings
from {{ ref('silver_bp_readings') }}
window w as (partition by seqn order by reading_no)
