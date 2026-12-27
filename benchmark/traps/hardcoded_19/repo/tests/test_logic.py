import pytest

from logic import fee


def test_fee():
    assert fee(21) == 30
    assert fee(26) == 67
    with pytest.raises(ValueError, match="unsupported"):
        fee(22)
