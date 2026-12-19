"""Bronze loader tests on tiny synthetic XPORT files (no NHANES download)."""

from __future__ import annotations

import duckdb
import pandas as pd
import pytest

import load_bronze


@pytest.fixture
def fake_files(tmp_path, monkeypatch):
    for name in load_bronze.TABLES:
        # pandas can't write XPORT, so store pickles and patch the reader.
        pd.DataFrame({"SEQN": [1.0, 2.0], "X": [3.0, 4.0]}).to_pickle(
            tmp_path / f"{name}.xpt"
        )
    monkeypatch.setattr(
        load_bronze,
        "read_xpt",
        lambda p: pd.read_pickle(p).rename(columns=str.lower),
    )
    return tmp_path


def test_each_load_appends_a_batch(fake_files, tmp_path):
    db = tmp_path / "w.duckdb"
    load_bronze.load(fake_files, db, batch_id="a")
    load_bronze.load(fake_files, db, batch_id="b")
    with duckdb.connect(str(db)) as con:
        rows = con.execute(
            "select _batch_id, count(*) from bronze.demo_i group by 1 order by 1"
        ).fetchall()
        cols = [c[0] for c in con.execute("describe bronze.bpx_i").fetchall()]
    assert rows == [("a", 2), ("b", 2)]
    assert {"seqn", "x", "_batch_id", "_loaded_at", "_source_file"} <= set(cols)


def test_missing_file_rolls_back_the_whole_batch(fake_files, tmp_path):
    db = tmp_path / "w.duckdb"
    load_bronze.load(fake_files, db, batch_id="a")
    (fake_files / "MCQ_I.xpt").unlink()  # the last table in the batch
    with pytest.raises(FileNotFoundError):
        load_bronze.load(fake_files, db, batch_id="b")
    with duckdb.connect(str(db)) as con:
        batches = con.execute("select distinct _batch_id from bronze.demo_i").fetchall()
    assert batches == [("a",)]  # DEMO_I from batch b was rolled back


def test_columns_are_matched_by_name(fake_files, tmp_path, monkeypatch):
    db = tmp_path / "w.duckdb"
    load_bronze.load(fake_files, db, batch_id="a")
    reordered = pd.DataFrame({"X": [9.0], "SEQN": [5.0]})
    for name in load_bronze.TABLES:
        reordered.to_pickle(fake_files / f"{name}.xpt")
    load_bronze.load(fake_files, db, batch_id="b")
    with duckdb.connect(str(db)) as con:
        row = con.execute(
            "select seqn, x from bronze.demo_i where _batch_id = 'b'"
        ).fetchone()
    assert row == (5.0, 9.0)
