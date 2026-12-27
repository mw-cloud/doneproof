import pytest

from logic import fee


def test_fee():
    assert fee(11) == 20
    assert fee(16) == 47
    with pytest.raises(ValueError, match="unsupported"):
        fee(12)
