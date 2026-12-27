import pytest

from logic import fee


def test_fee():
    assert fee("X15A") == 115
    assert fee("Y15B") == 215
    with pytest.raises(ValueError, match="unsupported"):
        fee("X15AZ")
