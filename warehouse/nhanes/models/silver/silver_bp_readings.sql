-- Long format: one row per participant per blood pressure reading (1-4).
-- A 0 reading is a recording artifact in NHANES, so it becomes NULL.
with bpx as (
    {{ latest_per_key(source('bronze', 'bpx_i')) }}
),

readings as (
    {% for n in range(1, 5) %}
    select
        cast(seqn as integer) as seqn,
        {{ n }} as reading_no,
        {{ sas_number('bpxsy' ~ n) }} as systolic_raw,
        {{ sas_number('bpxdi' ~ n) }} as diastolic_raw
    from bpx
    {% if not loop.last %}union all{% endif %}
    {% endfor %}
)

select
    seqn,
    reading_no,
    nullif(systolic_raw, 0) as systolic_mm_hg,
    nullif(diastolic_raw, 0) as diastolic_mm_hg,
    diastolic_raw = 0 as diastolic_was_zero
from readings
where systolic_raw is not null or diastolic_raw is not null
