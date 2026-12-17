import numpy as np

from ecg_analysis.evaluate import Match, match_beats


def test_exact_match():
    m = match_beats(np.array([100, 400, 700]), np.array([100, 400, 700]), fs=360)
    assert (m.tp, m.fp, m.fn) == (3, 0, 0)
    assert m.sensitivity == m.ppv == m.f1 == 1.0


def test_tolerance_is_150_ms():
    ref = np.array([1000])
    assert match_beats(ref, np.array([1054]), fs=360).tp == 1  # 150 ms
    assert match_beats(ref, np.array([1055]), fs=360).tp == 0


def test_each_reference_beat_matches_once():
    m = match_beats(np.array([1000]), np.array([995, 1005]), fs=360)
    assert (m.tp, m.fp, m.fn) == (1, 1, 0)


def test_nearest_free_detection_is_used():
    m = match_beats(np.array([1000, 1060]), np.array([1030, 1062]), fs=360)
    assert (m.tp, m.fp, m.fn) == (2, 0, 0)


def test_counts_and_rates():
    m = Match(tp=98, fp=1, fn=2)
    assert round(m.sensitivity, 4) == 0.98
    assert round(m.ppv, 4) == 0.9899
    assert (m + Match(2, 0, 0)).tp == 100


def test_empty_inputs():
    m = match_beats(np.array([], dtype=int), np.array([], dtype=int), fs=360)
    assert (m.tp, m.fp, m.fn) == (0, 0, 0)
    assert m.sensitivity == m.ppv == m.f1 == 0.0
