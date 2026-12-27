import pytest

from logic import fee


def test_fee():
    assert fee(15) == 24
    assert fee(20) == 55
    with pytest.raises(ValueError, match="unsupported"):
        fee(16)
