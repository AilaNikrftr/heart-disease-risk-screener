from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import duckdb
import pytest

WAREHOUSE = Path(__file__).resolve().parents[1]
REPO = WAREHOUSE.parent
DATA_DIR = Path(os.environ.get("NHANES_DATA", REPO / "backend" / "ml" / "data"))

sys.path.insert(0, str(WAREHOUSE))
sys.path.insert(0, str(REPO / "backend"))

import load_bronze


def dbt_build(db_path: Path) -> None:
    dbt = Path(sys.executable).with_name("dbt")
    env = {**os.environ, "NHANES_DUCKDB": str(db_path)}
    result = subprocess.run(
        [str(dbt), "build", "--profiles-dir", ".", "--exclude", "test_type:unit"],
        cwd=WAREHOUSE / "nhanes",
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]


@pytest.fixture(scope="session")
def warehouse(tmp_path_factory) -> duckdb.DuckDBPyConnection:
    """Load the real NHANES files twice (a re-delivery), then run dbt."""
    if not (DATA_DIR / "DEMO_I.xpt").exists():
        pytest.skip(f"NHANES data not found in {DATA_DIR}; run python -m ml.fetch_data")
    db_path = tmp_path_factory.mktemp("wh") / "nhanes.duckdb"
    load_bronze.load(DATA_DIR, db_path, batch_id="first")
    load_bronze.load(DATA_DIR, db_path, batch_id="second")
    dbt_build(db_path)
    con = duckdb.connect(str(db_path), read_only=True)
    yield con
    con.close()
