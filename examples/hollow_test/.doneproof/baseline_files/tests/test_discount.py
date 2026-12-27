from app.discount import apply_discount


def test_apply_discount_runs():
    result = apply_discount(100, 10)
    assert result is not None


def test_zero_discount_runs():
    assert apply_discount(50, 0) == 50
