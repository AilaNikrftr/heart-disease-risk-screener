"""Append raw NHANES tables to the bronze layer of a DuckDB warehouse.

Bronze is append-only: every run adds a new batch with its own batch id,
load time and source file, and never updates or deletes rows. Loading the
same file twice (a re-delivery or a retried job) therefore leaves duplicate
participant rows in bronze. The silver models keep only the latest copy.

Usage:
    python load_bronze.py --data ../backend/ml/data --db nhanes.duckdb
"""

from __future__ import annotations

import argparse
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pandas as pd

# Every table the silver layer reads. Bronze keeps all of their columns.
TABLES = ["DEMO_I", "BMX_I", "BPX_I", "TCHOL_I", "HDL_I", "SMQ_I", "DIQ_I", "MCQ_I"]


def read_xpt(path: Path) -> pd.DataFrame:
    # XPORT files record no text encoding; NHANES text fields are plain ASCII.
    df = pd.read_sas(path, format="xport", encoding="latin-1")
    df.columns = [c.lower() for c in df.columns]
    return df


def load(data_dir: Path, db_path: Path, batch_id: str | None = None) -> dict[str, int]:
    batch_id = batch_id or uuid.uuid4().hex[:12]
    loaded_at = datetime.now(UTC).replace(tzinfo=None)
    counts: dict[str, int] = {}
    con = duckdb.connect(str(db_path))
    try:
        con.execute("create schema if not exists bronze")
        con.execute("begin")
        for name in TABLES:
            path = data_dir / f"{name}.xpt"
            if not path.exists():
                raise FileNotFoundError(
                    f"{path} is missing; run python -m ml.fetch_data in backend/"
                )
            df = read_xpt(path)
            df["_batch_id"] = batch_id
            df["_loaded_at"] = loaded_at
            df["_source_file"] = path.name
            table = f"bronze.{name.lower()}"
            con.register("incoming", df)
            exists = con.execute(
                "select count(*) from information_schema.tables "
                "where table_schema = 'bronze' and table_name = ?",
                [name.lower()],
            ).fetchone()[0]
            if exists:
                # BY NAME so a re-ordered file still lands in the right columns.
                con.execute(f"insert into {table} by name select * from incoming")
            else:
                con.execute(f"create table {table} as select * from incoming")
            con.unregister("incoming")
            counts[name] = len(df)
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    finally:
        con.close()
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=Path("../backend/ml/data"))
    parser.add_argument("--db", type=Path, default=Path("nhanes.duckdb"))
    parser.add_argument("--batch-id")
    args = parser.parse_args(argv)
    counts = load(args.data, args.db, args.batch_id)
    for name, n in counts.items():
        print(f"  bronze.{name.lower()}: +{n} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
