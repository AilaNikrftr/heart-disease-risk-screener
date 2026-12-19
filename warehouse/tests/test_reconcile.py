"""Check the dbt warehouse against the Python feature code the model trains on."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from conftest import DATA_DIR
from ml.features import FEATURES, TABLES, TARGET, build_dataset


def read_tables(snap_underflow: bool) -> dict[str, pd.DataFrame]:
    tables = {}
    for name in TABLES:
        df = pd.read_sas(DATA_DIR / f"{name}.xpt", format="xport", encoding="latin-1")
        if snap_underflow:
            numeric = df.select_dtypes("number").columns
            tiny = df[numeric].abs().lt(1e-70) & df[numeric].ne(0)
            df[numeric] = df[numeric].mask(tiny, 0.0)
        tables[name] = df
    return tables


def gold_features(con) -> pd.DataFrame:
    return con.execute(
        f"select seqn, {', '.join(FEATURES)}, {TARGET} "
        "from gold.gold_adult_features order by seqn"
    ).df()


def test_bronze_holds_both_loads(warehouse):
    batches = warehouse.execute(
        "select _batch_id, count(*) from bronze.demo_i group by 1 order by 1"
    ).fetchall()
    assert [b for b, _ in batches] == ["first", "second"]
    assert batches[0][1] == batches[1][1]


def test_silver_has_one_row_per_participant(warehouse):
    total, distinct, batches = warehouse.execute(
        "select count(*), count(distinct seqn), list(distinct source_batch_id) "
        "from silver.silver_participants"
    ).fetchone()
    assert total == distinct
    assert batches == ["second"]  # the newer load wins


def test_gold_matches_python_features_row_for_row(warehouse):
    """With SAS zeros read correctly, dbt and pandas build the same table."""
    expected = build_dataset(read_tables(snap_underflow=True))
    gold = gold_features(warehouse)

    assert len(gold) == len(expected) == 5674
    actual = gold[FEATURES + [TARGET]].reset_index(drop=True)
    actual[TARGET] = actual[TARGET].astype(int)
    pd.testing.assert_frame_equal(
        actual, expected, check_dtype=False, rtol=1e-9, atol=1e-9
    )


def test_underflow_zeros_only_change_diastolic(warehouse):
    """Read raw, XPORT zeros arrive as 5.4e-79 and slip past replace(0, nan).

    This pins down exactly which values the warehouse treats differently
    from the current training code: diastolic averages, nothing else.
    """
    raw = build_dataset(read_tables(snap_underflow=False))
    gold = gold_features(warehouse)[FEATURES + [TARGET]]

    for column in FEATURES + [TARGET]:
        a, b = gold[column].to_numpy(float), raw[column].to_numpy(float)
        same = np.isclose(a, b, rtol=1e-9, atol=1e-9, equal_nan=True)
        if column == "diastolic_bp":
            assert (~same).sum() > 0
        else:
            assert same.all(), column


@pytest.mark.parametrize(
    "table", ["silver.silver_bp_readings", "gold.gold_bp_reading_changes"]
)
def test_reading_tables_have_unique_keys(warehouse, table):
    dupes = warehouse.execute(
        f"select count(*) from (select seqn, reading_no from {table} "
        "group by 1, 2 having count(*) > 1)"
    ).fetchone()[0]
    assert dupes == 0
