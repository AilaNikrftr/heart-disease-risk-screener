"""Beat-by-beat comparison of detections with reference annotations.

Follows the ANSI/AAMI EC57 convention: a detection within 150 ms of a
reference beat is a true positive, each reference beat is matched at most
once, and results are reported as sensitivity (Se) and positive
predictivity (+P).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Match:
    tp: int
    fp: int
    fn: int

    @property
    def sensitivity(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 0.0

    @property
    def ppv(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 0.0

    @property
    def f1(self) -> float:
        s, p = self.sensitivity, self.ppv
        return 2 * s * p / (s + p) if s + p else 0.0

    def __add__(self, other: Match) -> Match:
        return Match(self.tp + other.tp, self.fp + other.fp, self.fn + other.fn)


def match_beats(reference: np.ndarray, detected: np.ndarray, fs: float, tolerance: float = 0.150) -> Match:
    """Greedy nearest matching of sorted sample indices within ``tolerance`` s."""
    ref = np.sort(np.asarray(reference, dtype=int))
    det = np.sort(np.asarray(detected, dtype=int))
    tol = round(tolerance * fs)
    used = np.zeros(det.size, dtype=bool)
    tp = 0
    for r in ref:
        lo, hi = np.searchsorted(det, r - tol), np.searchsorted(det, r + tol, side="right")
        best, best_dist = -1, tol + 1
        for j in range(lo, hi):
            if not used[j] and abs(det[j] - r) < best_dist:
                best, best_dist = j, abs(det[j] - r)
        if best >= 0:
            used[best] = True
            tp += 1
    return Match(tp=tp, fp=int(det.size - used.sum()), fn=int(ref.size - tp))
