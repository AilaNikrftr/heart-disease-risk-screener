-- One row per NHANES participant: the latest bronze copy, recoded.
with demo as (
    {{ latest_per_key(source('bronze', 'demo_i')) }}
)

select
    cast(seqn as integer) as seqn,
    {{ sas_number('ridageyr') }} as age_years,
    case riagendr when 1 then 'male' when 2 then 'female' end as sex,
    {{ sas_number('ridageyr') }} >= 20 as is_adult,
    _batch_id as source_batch_id
from demo
