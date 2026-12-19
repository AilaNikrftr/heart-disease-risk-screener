-- Questionnaire answers recoded to 1/0/NULL. Refused (7) and don't know (9)
-- become NULL so nothing downstream sees NHANES codes.
with participants as (
    select seqn from {{ ref('silver_participants') }}
),

smq as ({{ latest_per_key(source('bronze', 'smq_i')) }}),
diq as ({{ latest_per_key(source('bronze', 'diq_i')) }}),
mcq as ({{ latest_per_key(source('bronze', 'mcq_i')) }})

select
    p.seqn,
    -- SMQ040 (smokes now: 1 daily, 2 some days, 3 not at all) wins over
    -- SMQ020 (never smoked 100 cigarettes means not a current smoker).
    case
        when smq.smq040 in (1, 2) then 1
        when smq.smq040 = 3 then 0
        when smq.smq020 = 2 then 0
    end as current_smoker,
    -- DIQ010: 1 yes, 2 no, 3 borderline (counted as no diagnosis).
    case diq.diq010 when 1 then 1 when 2 then 0 when 3 then 0 end as diabetes,
    {{ yes_no('mcq.mcq160c') }} as told_coronary_heart_disease,
    {{ yes_no('mcq.mcq160d') }} as told_angina,
    {{ yes_no('mcq.mcq160e') }} as told_heart_attack
from participants as p
left join smq on smq.seqn = p.seqn
left join diq on diq.seqn = p.seqn
left join mcq on mcq.seqn = p.seqn
