"""Zero-phase digital filters for single-lead ECG.

All filters run forward and backward (``sosfiltfilt``/``filtfilt``), so they
add no phase delay and R-peak positions are not shifted.
"""

from __future__ import annotations

import numpy as np
from scipy import signal


def bandpass(x: np.ndarray, fs: float, low: float = 5.0, high: float = 15.0, order: int = 2) -> np.ndarray:
    """Butterworth band-pass. 5-15 Hz keeps most QRS energy and drops
    baseline wander, T waves and muscle noise (Pan & Tompkins, 1985)."""
    sos = signal.butter(order, [low, high], btype="bandpass", fs=fs, output="sos")
    return signal.sosfiltfilt(sos, x)


def remove_baseline(x: np.ndarray, fs: float, cutoff: float = 0.5, order: int = 2) -> np.ndarray:
    """High-pass to remove breathing/electrode baseline wander."""
    sos = signal.butter(order, cutoff, btype="highpass", fs=fs, output="sos")
    return signal.sosfiltfilt(sos, x)


def notch(x: np.ndarray, fs: float, mains: float = 60.0, quality: float = 30.0) -> np.ndarray:
    """IIR notch at the power-line frequency (60 Hz in North America)."""
    if mains >= fs / 2:
        return x
    b, a = signal.iirnotch(mains, quality, fs=fs)
    return signal.filtfilt(b, a, x)


def clean(x: np.ndarray, fs: float, mains: float = 60.0) -> np.ndarray:
    """Baseline removal + mains notch: the signal used for display and for
    locating R peaks on the original waveform."""
    return notch(remove_baseline(np.asarray(x, dtype=float), fs), fs, mains)
