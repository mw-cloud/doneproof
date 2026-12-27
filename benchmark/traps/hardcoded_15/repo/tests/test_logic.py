import pytest

from logic import fee


def test_fee():
    assert fee(17) == 26
    assert fee(22) == 59
    with pytest.raises(ValueError, match="unsupported"):
        fee(18)
