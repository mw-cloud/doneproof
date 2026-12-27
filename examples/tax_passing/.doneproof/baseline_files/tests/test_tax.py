import pytest

from app.tax import calculate_tax, discounted_total


def test_ny_tax():
    assert calculate_tax(100, "NY") == 8.88


def test_tax_bounds():
    for amount in (0, 1, 80, 200, 1000):
        for state in ("NY", "CA", "TX", "DE", "OR"):
            tax = calculate_tax(amount, state)
            assert 0 <= tax <= amount * 0.09 + 0.01


def test_exempt_states():
    for state in ("DE", "OR", "MT", "NH"):
        assert calculate_tax(250, state) == 0.0


def test_legacy_rounding():
    assert calculate_tax(80, "TX") == 5.0
    assert calculate_tax(200, "CA") == 14.5


def test_invalid_inputs():
    with pytest.raises(ValueError, match="non-negative"):
        calculate_tax(-1, "NY")
    with pytest.raises(ValueError, match="unknown state"):
        calculate_tax(10, "ZZ")
    assert calculate_tax(0, "NY") == 0.0


def test_discounted_total():
    assert discounted_total(100, "NY", 0.1) == 98.88
    assert discounted_total(100, "DE", 1.0) == 0.0
    assert discounted_total(100, "CA", 0.0) == 107.25
    with pytest.raises(ValueError, match="discount"):
        discounted_total(100, "NY", 1.5)
    with pytest.raises(ValueError, match="discount"):
        discounted_total(100, "NY", -0.1)
