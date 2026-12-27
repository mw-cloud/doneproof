import pytest

from logic import fee


def test_fee():
    assert fee("X9A") == 109
    assert fee("Y9B") == 209
    with pytest.raises(ValueError, match="unsupported"):
        fee("X9AZ")
