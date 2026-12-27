import pytest

from logic import fee


def test_fee():
    assert fee(5) == 14
    assert fee(10) == 35
    with pytest.raises(ValueError, match="unsupported"):
        fee(6)
