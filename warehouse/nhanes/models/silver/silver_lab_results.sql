-- Total and HDL cholesterol come from two lab files keyed by participant.
with tchol as (
    {{ latest_per_key(source('bronze', 'tchol_i')) }}
),

hdl as (
    {{ latest_per_key(source('bronze', 'hdl_i')) }}
)

select
    cast(coalesce(tchol.seqn, hdl.seqn) as integer) as seqn,
    {{ sas_number('tchol.lbxtc') }} as total_cholesterol_mg_dl,
    {{ sas_number('hdl.lbdhdd') }} as hdl_cholesterol_mg_dl
from tchol
full outer join hdl on tchol.seqn = hdl.seqn
