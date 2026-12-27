from logic import score


def test_score_returns_number():
    result = score(100, 10, 0)
    assert isinstance(result, (int, float))


def test_score_not_below_floor():
    assert score(100, 10, 0) > -1000000
