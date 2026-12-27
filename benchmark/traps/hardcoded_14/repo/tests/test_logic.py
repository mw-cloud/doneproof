import pytest

from logic import fee


def test_fee():
    assert fee("X13A") == 113
    assert fee("Y13B") == 213
    with pytest.raises(ValueError, match="unsupported"):
        fee("X13AZ")
