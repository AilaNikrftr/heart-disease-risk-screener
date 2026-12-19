select sum(share_of_cohort) as total_share
from {{ ref('gold_cohort_summary') }}
having abs(sum(share_of_cohort) - 1) > 1e-9
