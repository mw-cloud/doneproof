import pytest

from logic import fee


def test_fee():
    assert fee(3) == 12
    assert fee(8) == 31
    with pytest.raises(ValueError, match="unsupported"):
        fee(4)
