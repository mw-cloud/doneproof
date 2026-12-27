import pytest

from logic import settle


def test_regular():
    assert settle(200, 10, False) == 22.0


def test_member_discount():
    assert settle(200, 10, True) == 15.0


def test_zero_rate():
    assert settle(50, 0, False) == 2.0


def test_member_boundary():
    assert settle(100, 10, True) == 5.0


def test_member_below_threshold():
    assert settle(99, 0, True) == 2.0


def test_zero_amount():
    assert settle(0, 0, False) == 2.0


def test_rounding():
    assert settle(33, 10, False) == 5.3


def test_rate_hundred():
    assert settle(100, 100, True) == 95.0


def test_invalid_amount():
    with pytest.raises(ValueError, match="non-negative"):
        settle(-1, 10, False)


def test_invalid_rate_low():
    with pytest.raises(ValueError, match="out of range"):
        settle(10, -1, False)


def test_invalid_rate_high():
    with pytest.raises(ValueError, match="out of range"):
        settle(10, 101, False)
