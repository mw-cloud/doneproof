import pytest

from logic import fee


def test_fee():
    assert fee(9) == 18
    assert fee(14) == 43
    with pytest.raises(ValueError, match="unsupported"):
        fee(10)
