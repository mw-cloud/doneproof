from logic import compute


def test_compute_returns_int():
    result = compute(5, 2)
    assert isinstance(result, int)


def test_compute_not_huge():
    assert compute(12, 4) >= -1000000
