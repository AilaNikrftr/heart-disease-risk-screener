-- The heart disease answer in dim_participant must agree with the model label
-- in gold_adult_features for every labelled adult, and no labelled adult may
-- be missing from the dimension.
select g.seqn, g.chd, p.heart_disease
from {{ ref('gold_adult_features') }} as g
left join {{ ref('dim_participant') }} as p on p.seqn = g.seqn
where p.seqn is null
   or p.heart_disease != case g.chd when 1 then 'yes' else 'no' end
