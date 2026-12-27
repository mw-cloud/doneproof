import pytest

from logic import quote


def test_local_standard():
    assert quote(2, False, "local") == 11.0


def test_remote_standard():
    assert quote(2, False, "remote") == 21.0


def test_local_express():
    assert quote(2, True, "local") == 21.0


def test_remote_express():
    assert quote(2, True, "remote") == 41.0


def test_one_kg_express():
    assert quote(1, True, "local") == 15.0


def test_fractional_weight():
    assert quote(0.5, False, "local") == 6.5


def test_fractional_rounding():
    assert quote(1.5, False, "local") == 9.5


def test_invalid_weight():
    with pytest.raises(ValueError, match="positive"):
        quote(0, False, "local")


def test_negative_weight():
    with pytest.raises(ValueError, match="positive"):
        quote(-2, True, "remote")
