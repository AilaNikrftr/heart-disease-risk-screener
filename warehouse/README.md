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
```

| Layer | Tables | What happens there |
|---|---|---|
| Bronze | `demo_i`, `bpx_i`, `mcq_i`, … | Every column the CDC ships, plus `_batch_id`, `_loaded_at`, `_source_file`. Loads append inside one transaction, so a failed load leaves nothing behind. |
| Silver | `silver_participants`, `silver_bp_readings`, `silver_lab_results`, `silver_body_measures`, `silver_health_history` | Deduplication (`ROW_NUMBER()` over each participant, newest load wins), NHANES codes recoded to 1/0/NULL, blood pressure reshaped to one row per reading, SAS zero values repaired. |
| Gold | `gold_adult_features` | The model's training table: 5,674 labelled adults, same columns as `backend/ml/features.py`. |
| Gold | `gold_bp_reading_changes` | `LAG` / `FIRST_VALUE ... IGNORE NULLS` per participant: how each reading differs from the previous and the first one. |
| Gold | `gold_adult_bp_percentiles` | `PERCENT_RANK`, `NTILE(4)` and the band median of systolic pressure within age band and sex. |
| Gold | `gold_cohort_summary` | Prevalence by age band and sex, with each group's share of the cohort, running totals and ranks. |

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

- **dbt data tests (39):** keys are unique and not null, foreign keys resolve
  (`relationships`), codes are in their allowed sets, and readings sit in
  physiological ranges (a custom `within_range` generic test). Singular tests
  check that dedup never loses a participant and that the cohort summary
  accounts for every adult.
- **dbt unit tests (5):** fixed input rows for the logic that is easy to get
  wrong: the newest load wins on a re-delivered file, zero and underflowed
  readings become NULL, the smoking answers combine in the right order, `LAG`
  across a missing reading, and the cohort window functions.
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
