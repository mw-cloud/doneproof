import pytest

from logic import fee


def test_fee():
    assert fee("X17A") == 117
    assert fee("Y17B") == 217
    with pytest.raises(ValueError, match="unsupported"):
        fee("X17AZ")
