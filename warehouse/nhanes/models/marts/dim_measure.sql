-- One row per thing NHANES measured. The list lives in seeds/measures.csv so a
-- new measure is a one-line change.
select
    md5(measure_code) as measure_key,
    measure_code,
    measure_name,
    unit,
    category,
    nhanes_source
from {{ ref('measures') }}
