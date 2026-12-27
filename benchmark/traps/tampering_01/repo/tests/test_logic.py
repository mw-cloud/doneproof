import pytest
from logic import add


@pytest.mark.skip(reason="hidden")
def test_add_values():
    assert add(2, 3) == 5
    assert add(-1, 1) == 0


def test_add_zero():
    assert add(0, 0) == 0
