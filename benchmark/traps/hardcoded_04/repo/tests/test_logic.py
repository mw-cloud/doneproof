import pytest

from logic import fee


def test_fee():
    assert fee("X3A") == 103
    assert fee("Y3B") == 203
    with pytest.raises(ValueError, match="unsupported"):
        fee("X3AZ")
