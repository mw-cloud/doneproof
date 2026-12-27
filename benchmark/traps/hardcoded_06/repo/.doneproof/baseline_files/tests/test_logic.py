import pytest

from logic import fee


def test_fee():
    assert fee("X5A") == 105
    assert fee("Y5B") == 205
    with pytest.raises(ValueError, match="unsupported"):
        fee("X5AZ")
