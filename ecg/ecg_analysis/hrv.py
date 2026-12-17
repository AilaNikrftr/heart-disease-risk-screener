"""Heart-rate variability from an R-peak series.

Time domain: mean NN, SDNN, RMSSD, pNN50, mean heart rate.
Frequency domain: the irregular NN series is resampled to an even 4 Hz
tachogram (cubic spline), detrended, and its Welch power spectrum is
integrated over the LF (0.04-0.15 Hz) and HF (0.15-0.40 Hz) bands.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
from scipy import interpolate, signal


@dataclass
class HRV:
    n_beats: int
    mean_nn_ms: float
    sdnn_ms: float
    rmssd_ms: float
    pnn50: float
    mean_hr_bpm: float
    lf_ms2: float | None = None
    hf_ms2: float | None = None
    lf_hf: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def rr_intervals(peaks: np.ndarray, fs: float) -> np.ndarray:
    """RR intervals in seconds between consecutive R peaks."""
    return np.diff(np.asarray(peaks, dtype=float)) / fs


def nn_mask(rr: np.ndarray, low: float = 0.3, high: float = 2.0, max_change: float = 0.2) -> np.ndarray:
    """True for intervals that look like normal-to-normal (NN) beats.

    Drops physiologically impossible intervals and any interval that differs
    by more than ``max_change`` from the median of its 5 neighbours, which
    removes ectopic beats and missed/extra detections.
    """
    rr = np.asarray(rr, dtype=float)
    ok = (rr >= low) & (rr <= high)
    if rr.size >= 5:
        padded = np.pad(rr, 2, mode="edge")
        local = np.array([np.median(padded[i : i + 5]) for i in range(rr.size)])
        ok &= np.abs(rr - local) <= max_change * local
    return ok


def frequency_domain(nn_times: np.ndarray, nn: np.ndarray, fs_resample: float = 4.0) -> tuple[float, float]:
    """LF and HF power (ms^2) of an NN series given each interval's end time (s)."""
    if nn_times[-1] - nn_times[0] < 120:
        raise ValueError("need at least 2 minutes of NN intervals for LF/HF")
    grid = np.arange(nn_times[0], nn_times[-1], 1.0 / fs_resample)
    tachogram = interpolate.CubicSpline(nn_times, nn * 1000.0)(grid)
    tachogram = signal.detrend(tachogram)
    nperseg = min(len(tachogram), int(256 * fs_resample / 4))
    f, pxx = signal.welch(tachogram, fs=fs_resample, nperseg=nperseg)

    def band(lo: float, hi: float) -> float:
        sel = (f >= lo) & (f < hi)
        return float(np.trapezoid(pxx[sel], f[sel]))

    return band(0.04, 0.15), band(0.15, 0.40)


def compute_hrv(peaks: np.ndarray, fs: float) -> HRV:
    """HRV summary of an R-peak series (sample indices)."""
    rr = rr_intervals(peaks, fs)
    if rr.size < 3:
        raise ValueError("need at least 4 beats")
    mask = nn_mask(rr)
    nn = rr[mask]
    # Successive differences only between intervals that are both NN and adjacent.
    adjacent = mask[1:] & mask[:-1]
    diffs = np.diff(rr)[adjacent] * 1000.0
    result = HRV(
        n_beats=len(peaks),
        mean_nn_ms=float(nn.mean() * 1000.0),
        sdnn_ms=float(nn.std(ddof=1) * 1000.0),
        rmssd_ms=float(np.sqrt(np.mean(diffs**2))) if diffs.size else 0.0,
        pnn50=float(np.mean(np.abs(diffs) > 50.0)) if diffs.size else 0.0,
        mean_hr_bpm=float(60.0 / nn.mean()),
    )
    end_times = (np.asarray(peaks[1:], dtype=float) / fs)[mask]
    try:
        lf, hf = frequency_domain(end_times, nn)
    except ValueError:
        return result
    result.lf_ms2, result.hf_ms2 = lf, hf
    result.lf_hf = lf / hf if hf > 0 else None
    return result
