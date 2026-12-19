with bmx as (
    {{ latest_per_key(source('bronze', 'bmx_i')) }}
)

select
    cast(seqn as integer) as seqn,
    {{ sas_number('bmxbmi') }} as bmi
from bmx
