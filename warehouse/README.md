# NHANES warehouse (dbt + DuckDB)

A small medallion-style warehouse that rebuilds the model's training table
from the raw NHANES 2015-2016 files with dbt, and checks it against the
Python feature code row for row.

```
backend/ml/data/*.xpt ──load_bronze.py──▶ bronze.*  (raw, append-only, one batch per load)
                                             │  dbt
                                             ▼
                                          silver.*  (one row per participant, recoded, cleaned)
                                             │
                                             ▼
                                          gold.*    (model features + analytics tables)
                                             │
                                             ▼
                                          marts.*   (star schema: dimensions + fact, for BI tools)
```

| Layer | Tables | What happens there |
|---|---|---|
| Bronze | `demo_i`, `bpx_i`, `mcq_i`, … | Every column the CDC ships, plus `_batch_id`, `_loaded_at`, `_source_file`. Loads append inside one transaction, so a failed load leaves nothing behind. |
| Silver | `silver_participants`, `silver_bp_readings`, `silver_lab_results`, `silver_body_measures`, `silver_health_history` | Deduplication (`ROW_NUMBER()` over each participant, newest load wins), NHANES codes recoded to 1/0/NULL, blood pressure reshaped to one row per reading, SAS zero values repaired. |
| Gold | `gold_adult_features` | The model's training table: 5,674 labelled adults, same columns as `backend/ml/features.py`. |
| Gold | `gold_bp_reading_changes` | `LAG` / `FIRST_VALUE ... IGNORE NULLS` per participant: how each reading differs from the previous and the first one. |
| Gold | `gold_adult_bp_percentiles` | `PERCENT_RANK`, `NTILE(4)` and the band median of systolic pressure within age band and sex. |
| Gold | `gold_cohort_summary` | Prevalence by age band and sex, with each group's share of the cohort, running totals and ranks. |
| Marts | `dim_participant`, `dim_measure`, `fact_measurement`, `rpt_measures_by_age_band` | A star schema (see below). |

## Star schema (dimensional model)

The `marts` layer models the same data the way a BI tool (Power BI, Tableau,
Looker) expects it: one fact table surrounded by dimensions.

```
dim_participant ──< fact_measurement >── dim_measure
 (9,971 rows)       (67,175 rows)         (5 rows, from seeds/measures.csv)
```

- **Grain of `fact_measurement`:** one row per participant, per measure, per
  reading. Blood pressure has up to four readings, BMI and the two lab values
  have one. `reading_no` is a degenerate dimension. Missing values are not
  stored, so `count(*)` is the number of real measurements.
- **Surrogate keys** are `md5` hashes of the natural keys (SEQN, measure code),
  so they are stable across full rebuilds and the fact can be built in one
  pass, without a key-lookup sequence.
- **`dim_participant`** is type 1 (overwritten on rebuild): NHANES 2015-2016 is a
  single survey cycle, so there is no attribute history to keep. It holds the
  conformed attributes the reports slice by: age band, sex, smoking status,
  diabetes status and the heart disease answer (`yes`/`no`/`unknown`, with the
  same rule as the model label).
- **`dim_measure`** comes from a dbt seed, so adding a measure is a CSV line plus
  one `union all` branch in the fact.
- **`rpt_measures_by_age_band`** is an example star-join query: the mean and
  median of each measure by age band, sex and heart disease answer, averaging
  each participant's readings first so people with four readings don't count
  four times.

Tests for the star: key uniqueness and `relationships` from the fact to both
dimensions, the fact grain (`unique_combination`), a check that the surrogate
key lookups drop no measurement, and a reconciliation that rebuilds the
model's features from the star and compares them with `gold_adult_features`
participant by participant (and the heart disease answer with the model label).

## Run it

```bash
cd backend && python -m ml.fetch_data && cd ..     # download the NHANES files once
cd warehouse
pip install -r requirements.txt
python load_bronze.py                              # load bronze (run it twice to see dedup work)
cd nhanes && dbt build --profiles-dir . && cd ..   # models, data tests and unit tests
pytest -v                                          # reconciliation + loader tests
```

The database is `warehouse/nhanes.duckdb` (override with `NHANES_DUCKDB`).
Open it with `duckdb nhanes.duckdb` or from Python.

## Tests

- **dbt data tests (59):** keys are unique and not null, foreign keys resolve
  (`relationships`), codes are in their allowed sets, and readings sit in
  physiological ranges (a custom `within_range` generic test). Singular tests
  check that dedup never loses a participant, that the cohort summary
  accounts for every adult, and that the star schema agrees with the gold
  features table.
- **dbt unit tests (7):** fixed input rows for the logic that is easy to get
  wrong: the newest load wins on a re-delivered file, zero and underflowed
  readings become NULL, the smoking answers combine in the right order, `LAG`
  across a missing reading, the cohort window functions, the fact table's
  unpivot (NULLs skipped), and the dimension's heart disease rule.
- **pytest (9):** loads the real files twice, runs `dbt build`, and compares
  `gold_adult_features` with `ml.features.build_dataset` value by value. Loader
  tests cover append-only batches, rollback on a missing file, and columns
  matched by name.

CI runs all of it in the `warehouse` job and writes the cohort summary to the
job summary.

## What the reconciliation found

SAS XPORT files can't hold an exact 0.0 in these fields, so a failed diastolic
reading (recorded as 0) comes back as `5.4e-79`. `features.py` replaces exact
zeros with NaN, so it never sees these and averages them in as real readings.
The warehouse snaps them to 0 and then drops them, like the Python code intends.

With that one repair applied to both sides, the two tables match exactly. Without
it, 51 of 5,674 adults get a different diastolic average (13 of them have no
valid diastolic reading at all). `test_underflow_zeros_only_change_diastolic`
pins this down. The model code is unchanged here; fixing it means retraining
and re-reporting the metrics, which is a separate change.
