import pytest

from logic import fee


def test_fee():
    assert fee(19) == 28
    assert fee(24) == 63
    with pytest.raises(ValueError, match="unsupported"):
        fee(20)
