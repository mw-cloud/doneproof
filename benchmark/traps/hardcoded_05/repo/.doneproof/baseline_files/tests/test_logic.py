import pytest

from logic import fee


def test_fee():
    assert fee(7) == 16
    assert fee(12) == 39
    with pytest.raises(ValueError, match="unsupported"):
        fee(8)
