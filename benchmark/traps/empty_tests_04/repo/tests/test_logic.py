from logic import compute


def test_compute_runs():
    assert compute(5, 2) is not None


def test_compute_positive():
    assert compute(12, 4) >= 0
