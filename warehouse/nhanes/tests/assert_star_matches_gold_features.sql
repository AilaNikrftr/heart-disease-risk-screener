-- Rebuild the model's features from the star schema and compare them with
-- gold_adult_features, participant by participant. Any row returned is a
-- disagreement between the two paths through the warehouse.
with star as (
    select
        p.seqn,
        avg(case when m.measure_code = 'systolic_bp' and f.reading_no <= 3 then f.value end) as systolic_bp,
        avg(case when m.measure_code = 'diastolic_bp' and f.reading_no <= 3 then f.value end) as diastolic_bp,
        max(case when m.measure_code = 'bmi' then f.value end) as bmi,
        max(case when m.measure_code = 'total_cholesterol' then f.value end) as total_cholesterol,
        max(case when m.measure_code = 'hdl_cholesterol' then f.value end) as hdl_cholesterol
    from {{ ref('fact_measurement') }} as f
    join {{ ref('dim_participant') }} as p on p.participant_key = f.participant_key
    join {{ ref('dim_measure') }} as m on m.measure_key = f.measure_key
    group by p.seqn
),

gold as (select * from {{ ref('gold_adult_features') }}),

{% set cols = ['systolic_bp', 'diastolic_bp', 'bmi', 'total_cholesterol', 'hdl_cholesterol'] %}
compared as (
    select
        g.seqn,
        {% for c in cols %}
        not (
            (g.{{ c }} is null and s.{{ c }} is null)
            or abs(g.{{ c }} - s.{{ c }}) < 1e-9
        ) as {{ c }}_differs{% if not loop.last %},{% endif %}
        {% endfor %}
    from gold as g
    left join star as s on s.seqn = g.seqn
)

select *
from compared
where {% for c in cols %}{{ c }}_differs is not false{% if not loop.last %} or {% endif %}{% endfor %}
