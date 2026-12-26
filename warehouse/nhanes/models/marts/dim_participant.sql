-- Participant dimension. Attributes are overwritten on each rebuild (type 1);
-- NHANES 2015-2016 is a single survey cycle, so there is no history to keep.
-- The surrogate key is a hash of the natural key (SEQN), so it is stable across
-- rebuilds and facts can be loaded without a lookup sequence.
select
    md5(cast(p.seqn as varchar)) as participant_key,
    p.seqn,
    p.sex,
    p.age_years,
    case
        when p.age_years < 20 then 'under 20'
        when p.age_years < 40 then '20-39'
        when p.age_years < 60 then '40-59'
        when p.age_years < 80 then '60-79'
        else '80+'  -- NHANES top-codes age at 80
    end as age_band,
    p.is_adult,
    case h.current_smoker
        when 1 then 'current smoker'
        when 0 then 'not a current smoker'
        else 'unknown'
    end as smoking_status,
    case h.diabetes when 1 then 'diabetes' when 0 then 'no diabetes' else 'unknown' end
        as diabetes_status,
    -- Same label rule as the model: known only when all three questions were answered.
    case
        when h.told_coronary_heart_disease is null
            or h.told_angina is null
            or h.told_heart_attack is null then 'unknown'
        when greatest(h.told_coronary_heart_disease, h.told_angina, h.told_heart_attack) = 1
            then 'yes'
        else 'no'
    end as heart_disease
from {{ ref('silver_participants') }} as p
left join {{ ref('silver_health_history') }} as h on h.seqn = p.seqn
