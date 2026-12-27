import pytest

from logic import fee


def test_fee():
    assert fee("X1A") == 101
    assert fee("Y1B") == 201
    with pytest.raises(ValueError, match="unsupported"):
        fee("X1AZ")
