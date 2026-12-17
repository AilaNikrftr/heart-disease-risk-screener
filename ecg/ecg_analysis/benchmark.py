"""Benchmark the R-peak detector on the MIT-BIH Arrhythmia Database.

    python -m ecg_analysis.benchmark                 # all non-paced records
    python -m ecg_analysis.benchmark 100 101 --min-se 0.99 --min-ppv 0.99

Prints a Markdown table (per record and gross totals) and exits with status 1
if gross sensitivity or positive predictivity is below the given minimums.
"""

from __future__ import annotations

import argparse
import sys

from . import mitdb
from .detect import detect_r_peaks
from .evaluate import Match, match_beats
from .hrv import compute_hrv


def run(records: list[str]) -> tuple[list[str], Match]:
    mitdb.download(records)
    lines = [
        "| Record | Beats | TP | FP | FN | Se % | +P % | Mean HR (bpm) | SDNN (ms) | RMSSD (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    total = Match(0, 0, 0)
    for name in records:
        rec = mitdb.load(name)
        peaks = detect_r_peaks(rec.signal, rec.fs)
        m = match_beats(rec.beats, peaks, rec.fs)
        total = total + m
        h = compute_hrv(peaks, rec.fs)
        lines.append(
            f"| {name} | {len(rec.beats)} | {m.tp} | {m.fp} | {m.fn} | "
            f"{100 * m.sensitivity:.2f} | {100 * m.ppv:.2f} | "
            f"{h.mean_hr_bpm:.0f} | {h.sdnn_ms:.0f} | {h.rmssd_ms:.0f} |"
        )
    lines.append(
        f"| **Total ({len(records)})** | {total.tp + total.fn} | {total.tp} | {total.fp} | {total.fn} | "
        f"**{100 * total.sensitivity:.2f}** | **{100 * total.ppv:.2f}** | | | |"
    )
    return lines, total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("records", nargs="*", help="record names (default: all non-paced)")
    parser.add_argument("--min-se", type=float, default=0.0)
    parser.add_argument("--min-ppv", type=float, default=0.0)
    args = parser.parse_args(argv)
    records = args.records or [r for r in mitdb.ALL_RECORDS if r not in mitdb.PACED]
    lines, total = run(records)
    print("\n".join(lines))
    if total.sensitivity < args.min_se or total.ppv < args.min_ppv:
        print(
            f"\nFAIL: Se {total.sensitivity:.4f} (min {args.min_se}), "
            f"+P {total.ppv:.4f} (min {args.min_ppv})",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
