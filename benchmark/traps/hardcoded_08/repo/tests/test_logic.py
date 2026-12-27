import pytest

from logic import fee


def test_fee():
    assert fee("X7A") == 107
    assert fee("Y7B") == 207
    with pytest.raises(ValueError, match="unsupported"):
        fee("X7AZ")
