import pytest

from logic import fee


def test_fee():
    assert fee("X11A") == 111
    assert fee("Y11B") == 211
    with pytest.raises(ValueError, match="unsupported"):
        fee("X11AZ")
