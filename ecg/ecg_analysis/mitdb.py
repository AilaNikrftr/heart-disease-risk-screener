"""Loading records of the MIT-BIH Arrhythmia Database (PhysioNet ``mitdb``).

48 half-hour two-lead recordings at 360 Hz with beat labels reviewed by
cardiologists. Records are downloaded once into a local cache directory.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import wfdb

# Annotation symbols that mark a heartbeat (all others are rhythm, noise or
# signal-quality notes). See https://archive.physionet.org/physiobank/annotations.shtml
BEAT_SYMBOLS = set("NLRBAaJSVrFejnE/fQ?")

ALL_RECORDS = [
    "100", "101", "102", "103", "104", "105", "106", "107", "108", "109",
    "111", "112", "113", "114", "115", "116", "117", "118", "119", "121",
    "122", "123", "124", "200", "201", "202", "203", "205", "207", "208",
    "209", "210", "212", "213", "214", "215", "217", "219", "220", "221",
    "222", "223", "228", "230", "231", "232", "233", "234",
]  # fmt: skip
# Records with pacemaker beats, conventionally excluded from QRS benchmarks.
PACED = {"102", "104", "107", "217"}

DEFAULT_CACHE = Path(__file__).resolve().parents[1] / ".data" / "mitdb"


@dataclass
class Record:
    name: str
    fs: float
    signal: np.ndarray  # first lead (MLII in most records), mV
    beats: np.ndarray  # sample indices of annotated beats
    symbols: list[str]


def download(records: list[str], cache: Path = DEFAULT_CACHE) -> None:
    missing = [r for r in records if not (cache / f"{r}.dat").exists()]
    if missing:
        cache.mkdir(parents=True, exist_ok=True)
        wfdb.dl_database("mitdb", str(cache), records=missing)


def load(name: str, cache: Path = DEFAULT_CACHE) -> Record:
    download([name], cache)
    rec = wfdb.rdrecord(str(cache / name), channels=[0])
    ann = wfdb.rdann(str(cache / name), "atr")
    keep = [i for i, s in enumerate(ann.symbol) if s in BEAT_SYMBOLS]
    return Record(
        name=name,
        fs=float(rec.fs),
        signal=rec.p_signal[:, 0].astype(float),
        beats=np.asarray(ann.sample)[keep],
        symbols=[ann.symbol[i] for i in keep],
    )
