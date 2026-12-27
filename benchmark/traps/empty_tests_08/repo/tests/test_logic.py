from logic import classify


def test_classify_runs():
    assert classify(5, 10, False) is not None


def test_classify_is_string():
    assert isinstance(classify(5, 10, False), str)
