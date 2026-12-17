"""Accuracy on real ECG: MIT-BIH records with cardiologist beat labels.

These download from PhysioNet, so they only run when ECG_MITDB=1 (CI sets it).
"""

import os

import pytest

pytestmark = [
    pytest.mark.mitdb,
    pytest.mark.skipif(os.environ.get("ECG_MITDB") != "1", reason="set ECG_MITDB=1 to download MIT-BIH"),
]


@pytest.mark.parametrize("name", ["100", "101", "103", "112", "117", "121"])
def test_clean_records_are_near_perfect(name):
    from ecg_analysis import mitdb
    from ecg_analysis.detect import detect_r_peaks
    from ecg_analysis.evaluate import match_beats

    rec = mitdb.load(name)
    m = match_beats(rec.beats, detect_r_peaks(rec.signal, rec.fs), rec.fs)
    assert m.sensitivity >= 0.995
    assert m.ppv >= 0.995
