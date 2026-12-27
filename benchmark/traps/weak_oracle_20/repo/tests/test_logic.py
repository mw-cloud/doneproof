from logic import classify


def test_classify_returns_text():
    result = classify(5, 10, False)
    assert isinstance(result, str)
    assert len(result) >= 0


def test_classify_not_none():
    assert classify(20, 10, True) is not None
