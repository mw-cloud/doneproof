import pytest

from logic import fee


def test_fee():
    assert fee("X19A") == 119
    assert fee("Y19B") == 219
    with pytest.raises(ValueError, match="unsupported"):
        fee("X19AZ")
