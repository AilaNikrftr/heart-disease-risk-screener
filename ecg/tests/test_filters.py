import numpy as np
from scipy import signal

from ecg_analysis.filters import bandpass, clean, notch, remove_baseline

FS = 360.0


def tone(freq, seconds=10.0, fs=FS):
    t = np.arange(int(seconds * fs)) / fs
    return np.sin(2 * np.pi * freq * t)


def rms(x):
    # Ignore the edges, where filtfilt has start-up transients.
    m = len(x) // 10
    return float(np.sqrt(np.mean(x[m:-m] ** 2)))


def test_bandpass_keeps_qrs_band_and_drops_baseline_and_mains():
    assert rms(bandpass(tone(10.0), FS)) > 0.9 * rms(tone(10.0))
    assert rms(bandpass(tone(0.3), FS)) < 0.01
    assert rms(bandpass(tone(60.0), FS)) < 0.05


def test_remove_baseline_drops_wander_only():
    assert rms(remove_baseline(tone(0.1), FS)) < 0.1
    assert rms(remove_baseline(tone(10.0), FS)) > 0.99 * rms(tone(10.0))


def test_notch_removes_mains_and_keeps_neighbouring_frequencies():
    assert rms(notch(tone(60.0), FS)) < 0.02
    assert rms(notch(tone(20.0), FS)) > 0.99 * rms(tone(20.0))


def test_notch_is_skipped_above_nyquist():
    x = tone(10.0, fs=100.0)
    assert np.array_equal(notch(x, 100.0), x)


def test_zero_phase_filtering_does_not_shift_a_peak():
    x = np.zeros(int(4 * FS))
    centre = int(2 * FS)
    x += signal.windows.gaussian(len(x), std=4)[np.arange(len(x)) - centre + len(x) // 2]
    assert abs(int(np.argmax(clean(x, FS))) - centre) <= 1
    assert abs(int(np.argmax(np.abs(bandpass(x, FS)))) - centre) <= 2
