import pytest

from logic import fee


def test_fee():
    assert fee(13) == 22
    assert fee(18) == 51
    with pytest.raises(ValueError, match="unsupported"):
        fee(14)
