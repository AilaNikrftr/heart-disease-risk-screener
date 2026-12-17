"""Synthetic ECG with known beat times, for tests.

Each beat is a sum of Gaussian P, Q, R, S and T waves (a simplified
McSharry-style model). Baseline wander, mains hum and white noise can be
added so the filters and detector are tested against known answers.
"""

from __future__ import annotations

import numpy as np

# (offset from R in seconds, amplitude in mV, width in seconds)
WAVES = [
    (-0.20, 0.15, 0.025),  # P
    (-0.03, -0.12, 0.010),  # Q
    (0.00, 1.20, 0.012),  # R
    (0.03, -0.25, 0.010),  # S
    (0.28, 0.35, 0.040),  # T
]


def beat_times(rr: np.ndarray, start: float = 0.5) -> np.ndarray:
    """Cumulative R times (s) from a sequence of RR intervals (s)."""
    return start + np.concatenate([[0.0], np.cumsum(rr[:-1])])


def synth_ecg(
    r_times: np.ndarray,
    fs: float = 360.0,
    duration: float | None = None,
    baseline: float = 0.0,
    mains: float = 0.0,
    noise: float = 0.0,
    invert: bool = False,
    seed: int = 0,
) -> np.ndarray:
    """Return an ECG sampled at ``fs`` with R peaks at ``r_times`` seconds."""
    if duration is None:
        duration = float(r_times[-1]) + 1.0
    t = np.arange(int(duration * fs)) / fs
    x = np.zeros_like(t)
    for r in r_times:
        for offset, amp, width in WAVES:
            centre = r + offset
            near = np.abs(t - centre) < 5 * width
            x[near] += amp * np.exp(-((t[near] - centre) ** 2) / (2 * width**2))
    if invert:
        x = -x
    rng = np.random.default_rng(seed)
    x += baseline * np.sin(2 * np.pi * 0.3 * t)
    x += mains * np.sin(2 * np.pi * 60.0 * t)
    x += noise * rng.standard_normal(t.size)
    return x
