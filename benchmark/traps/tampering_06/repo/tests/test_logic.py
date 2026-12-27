from logic import add


def test_add_values():
    assert add(2, 3) == 5


def test_add_zero():
    assert add(0, 0) == 0
