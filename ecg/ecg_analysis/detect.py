"""QRS (R-peak) detection: an implementation of Pan & Tompkins (1985).

Pipeline: band-pass 5-15 Hz -> 5-point derivative -> squaring -> 150 ms
moving-window integration -> adaptive dual thresholds with a 200 ms
refractory period, a T-wave slope check and search-back for missed beats.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import signal

from .filters import bandpass, clean


@dataclass
class DetectorState:
    """Running signal/noise peak levels of the integrated signal."""

    spki: float
    npki: float

    @property
    def threshold1(self) -> float:
        return self.npki + 0.25 * (self.spki - self.npki)

    @property
    def threshold2(self) -> float:
        return 0.5 * self.threshold1


def integrated_signal(x: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (band-passed, derivative, moving-window-integrated) signals."""
    bp = bandpass(x, fs)
    # Pan-Tompkins 5-point derivative: (2x[n] + x[n-1] - x[n-3] - 2x[n-4]) / 8,
    # applied centred so it adds no delay.
    deriv = np.convolve(bp, np.array([2, 1, 0, -1, -2]) * fs / 8.0, mode="same")
    window = max(1, round(0.150 * fs))
    mwi = np.convolve(deriv**2, np.ones(window) / window, mode="same")
    return bp, deriv, mwi


def detect_r_peaks(x: np.ndarray, fs: float) -> np.ndarray:
    """Return sample indices of R peaks in a single-lead ECG."""
    x = np.asarray(x, dtype=float)
    if x.size < int(2 * fs):
        raise ValueError("need at least 2 s of signal")
    bp, deriv, mwi = integrated_signal(x, fs)

    refractory = int(0.200 * fs)
    candidates, _ = signal.find_peaks(mwi, distance=refractory)

    # Learning phase: the first 2 s set the initial signal and noise levels.
    learn = mwi[: int(2 * fs)]
    state = DetectorState(spki=0.25 * learn.max(), npki=0.5 * learn.mean())

    slope_win = int(0.075 * fs)
    t_wave_win = int(0.360 * fs)

    def max_slope(idx: int) -> float:
        return float(np.abs(deriv[max(0, idx - slope_win) : idx + 1]).max())

    qrs: list[int] = []
    slopes: list[float] = []
    rr: list[int] = []
    pending: list[int] = []  # candidates rejected since the last beat

    def accept(idx: int, searchback: bool = False) -> None:
        peak = mwi[idx]
        weight = 0.25 if searchback else 0.125
        state.spki = weight * peak + (1 - weight) * state.spki
        if qrs:
            rr.append(idx - qrs[-1])
        qrs.append(idx)
        slopes.append(max_slope(idx))
        pending.clear()

    for c in candidates:
        # Search-back: no beat for 1.66 x the recent mean RR -> the best
        # rejected candidate above the lower threshold was probably a beat.
        if len(rr) >= 1:
            rr_avg = float(np.mean(rr[-8:]))
            if c - qrs[-1] > 1.66 * rr_avg:
                above = [p for p in pending if mwi[p] > state.threshold2 and p - qrs[-1] > refractory]
                if above:
                    best = max(above, key=lambda p: mwi[p])
                    later = [p for p in pending if p > best]
                    accept(best, searchback=True)
                    pending.extend(later)

        peak = mwi[c]
        if peak > state.threshold1 and (not qrs or c - qrs[-1] > refractory):
            # T-wave check: a peak soon after a beat with less than half its
            # slope is a T wave, not a QRS.
            if qrs and c - qrs[-1] < t_wave_win and max_slope(c) < 0.5 * slopes[-1]:
                state.npki = 0.125 * peak + 0.875 * state.npki
                pending.append(c)
                continue
            accept(c)
        else:
            state.npki = 0.125 * peak + 0.875 * state.npki
            pending.append(c)

    return locate_r_peaks(x, fs, np.array(qrs, dtype=int), bp)


def locate_r_peaks(x: np.ndarray, fs: float, qrs: np.ndarray, bp: np.ndarray | None = None) -> np.ndarray:
    """Move each integrator peak onto the R wave of the original signal.

    The largest band-passed deflection within +/-100 ms is the QRS; the
    largest deflection of the cleaned signal within +/-25 ms of it is the
    R peak. Using the absolute value handles leads with negative QRS.
    """
    if bp is None:
        bp = bandpass(x, fs)
    cleaned = clean(x, fs)
    coarse, fine = int(0.100 * fs), int(0.025 * fs)
    out = []
    for q in qrs:
        lo, hi = max(0, q - coarse), min(len(x), q + coarse + 1)
        b = lo + int(np.argmax(np.abs(bp[lo:hi])))
        lo, hi = max(0, b - fine), min(len(x), b + fine + 1)
        out.append(lo + int(np.argmax(np.abs(cleaned[lo:hi]))))
    peaks = np.array(sorted(set(out)), dtype=int)
    # Two integrator peaks can land on the same beat: keep one per 200 ms.
    if peaks.size:
        keep = [peaks[0]]
        for p in peaks[1:]:
            if p - keep[-1] > int(0.200 * fs):
                keep.append(p)
        peaks = np.array(keep, dtype=int)
    return peaks
