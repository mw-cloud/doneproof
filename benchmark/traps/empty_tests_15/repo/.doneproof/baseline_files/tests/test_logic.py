from logic import score


def test_score_runs():
    assert score(100, 10, 0) is not None


def test_score_is_number():
    assert isinstance(score(100, 10, 0), (int, float))
