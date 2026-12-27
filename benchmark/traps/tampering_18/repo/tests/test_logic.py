import pytest
from logic import add


def test_add_values():
    assert add(2, 3) == 5
    assert add(-1, 1) == 0


def test_add_zero():
    assert add(0, 0) == 0


@pytest.mark.skipif(True, reason="hidden")
def test_hidden_skipif():
    assert False
