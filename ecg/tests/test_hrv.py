import numpy as np
import pytest

from ecg_analysis.hrv import compute_hrv, frequency_domain, nn_mask, rr_intervals

FS = 1000.0


def peaks_from_rr(rr_s):
    return np.round(np.concatenate([[0.0], np.cumsum(rr_s)]) * FS).astype(int) + 500


def test_time_domain_matches_hand_computed_values():
    rr = np.array([0.80, 0.82, 0.78, 0.86, 0.80])
    h = compute_hrv(peaks_from_rr(rr), FS)
    diffs = np.diff(rr) * 1000  # 20, -40, 80, -60
    assert h.n_beats == 6
    assert h.mean_nn_ms == pytest.approx(812.0)
    assert h.sdnn_ms == pytest.approx(np.std(rr * 1000, ddof=1))
    assert h.rmssd_ms == pytest.approx(np.sqrt(np.mean(diffs**2)))
    assert h.pnn50 == pytest.approx(2 / 4)
    assert h.mean_hr_bpm == pytest.approx(60 / 0.812)
    assert h.lf_ms2 is None  # under 2 minutes: no spectrum


def test_rr_intervals_in_seconds():
    assert rr_intervals(np.array([0, 360, 720]), 360).tolist() == [1.0, 1.0]


def test_nn_mask_drops_ectopic_and_impossible_intervals():
    rr = np.array([0.8, 0.8, 0.8, 0.5, 1.1, 0.8, 0.8, 0.8, 0.1, 0.8])
    mask = nn_mask(rr)
    assert mask.tolist() == [True, True, True, False, False, True, True, True, False, True]


def test_ectopic_beat_does_not_inflate_rmssd():
    rr = np.full(60, 0.8)
    rr[30], rr[31] = 0.5, 1.1  # premature beat + compensatory pause
    assert compute_hrv(peaks_from_rr(rr), FS).rmssd_ms < 1.0


def test_respiratory_sinus_arrhythmia_shows_up_as_hf_power():
    # 5 minutes of RR modulated at 0.25 Hz (breathing): power should be in HF.
    t, rr = 0.0, []
    while t < 300:
        r = 0.8 + 0.05 * np.sin(2 * np.pi * 0.25 * t)
        rr.append(r)
        t += r
    h = compute_hrv(peaks_from_rr(np.array(rr)), FS)
    assert h.hf_ms2 > 10 * h.lf_ms2
    assert h.lf_hf < 0.1


def test_slow_modulation_shows_up_as_lf_power():
    t, rr = 0.0, []
    while t < 300:
        r = 0.8 + 0.05 * np.sin(2 * np.pi * 0.1 * t)
        rr.append(r)
        t += r
    h = compute_hrv(peaks_from_rr(np.array(rr)), FS)
    assert h.lf_hf > 10


def test_frequency_domain_needs_two_minutes():
    with pytest.raises(ValueError):
        frequency_domain(np.arange(0, 60, 0.8), np.full(75, 0.8))


def test_needs_at_least_four_beats():
    with pytest.raises(ValueError):
        compute_hrv(np.array([0, 800, 1600]), FS)
