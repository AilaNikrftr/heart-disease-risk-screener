import numpy as np
import pytest

from ecg_analysis.detect import detect_r_peaks
from ecg_analysis.evaluate import match_beats
from ecg_analysis.synthetic import beat_times, synth_ecg

FS = 360.0
TOL = int(0.010 * FS)  # synthetic R peaks should be found within 10 ms


def truth(r_times, fs=FS):
    return np.round(np.asarray(r_times) * fs).astype(int)


def check(x, r_times, fs=FS, tol=TOL):
    peaks = detect_r_peaks(x, fs)
    m = match_beats(truth(r_times, fs), peaks, fs, tolerance=tol / fs)
    return peaks, m


def test_regular_rhythm_every_beat_found_on_time():
    r = beat_times(np.full(60, 0.8))
    _, m = check(synth_ecg(r), r)
    assert (m.tp, m.fp, m.fn) == (60, 0, 0)


@pytest.mark.parametrize("rr", [0.4, 1.5])  # 150 bpm and 40 bpm
def test_fast_and_slow_heart_rates(rr):
    r = beat_times(np.full(40, rr))
    _, m = check(synth_ecg(r), r)
    assert m.fn == 0 and m.fp == 0


def test_variable_rhythm_with_respiratory_modulation():
    n = np.arange(120)
    rr = 0.85 + 0.06 * np.sin(2 * np.pi * n / 5) + np.random.default_rng(1).normal(0, 0.02, n.size)
    r = beat_times(rr)
    _, m = check(synth_ecg(r), r)
    assert m.fn == 0 and m.fp == 0


def test_robust_to_baseline_wander_mains_hum_and_noise():
    r = beat_times(np.full(80, 0.75))
    x = synth_ecg(r, baseline=0.8, mains=0.2, noise=0.05, seed=3)
    _, m = check(x, r)
    assert m.fn == 0 and m.fp == 0


def test_inverted_lead_peaks_found():
    r = beat_times(np.full(40, 0.9))
    _, m = check(synth_ecg(r, invert=True), r)
    assert m.fn == 0 and m.fp == 0


def test_tall_t_waves_are_not_counted_as_beats():
    from ecg_analysis import synthetic

    tall = [(o, 0.9 if o == 0.28 else a, w) for o, a, w in synthetic.WAVES]
    r = beat_times(np.full(50, 0.9))
    original = synthetic.WAVES
    synthetic.WAVES = tall
    try:
        x = synth_ecg(r)
    finally:
        synthetic.WAVES = original
    _, m = check(x, r)
    assert m.fp == 0 and m.fn == 0


def test_search_back_recovers_a_low_amplitude_beat():
    r = beat_times(np.full(40, 0.8))
    x = synth_ecg(r)
    # Shrink beat 25 to 45% of normal height. The integrator squares the slope, so its
    # peak is ~20% of normal: below threshold 1 (~25%), above threshold 2 (~12.5%).
    i = int(r[25] * FS)
    w = int(0.25 * FS)
    x[i - w : i + w] *= 0.45
    _, m = check(x, r)
    assert m.fn == 0 and m.fp == 0


def test_pause_does_not_create_false_beats():
    rr = np.full(40, 0.8)
    rr[20] = 2.4  # a 2.4 s sinus pause
    r = beat_times(rr)
    _, m = check(synth_ecg(r, noise=0.02), r)
    assert m.fn == 0 and m.fp == 0


def test_other_sampling_rate():
    fs = 250.0
    r = beat_times(np.full(40, 0.8))
    _, m = check(synth_ecg(r, fs=fs), r, fs=fs, tol=int(0.012 * fs))
    assert m.fn == 0 and m.fp == 0


def test_rejects_too_short_signal():
    with pytest.raises(ValueError):
        detect_r_peaks(np.zeros(100), FS)
