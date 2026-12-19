-- Deduplication must drop repeat loads only, never a participant.
select bronze_participants, silver_participants
from (
    select
        (select count(distinct seqn) from {{ source('bronze', 'demo_i') }}) as bronze_participants,
        (select count(*) from {{ ref('silver_participants') }}) as silver_participants
)
where bronze_participants != silver_participants
