import pytest

from app.fees import city_tax, shipping_fee


def test_shipping_fee():
    assert shipping_fee(3) == 12
    assert shipping_fee(7) == 25
    assert shipping_fee(11) == 40
    with pytest.raises(ValueError, match="unsupported"):
        shipping_fee(5)


def test_city_tax():
    assert city_tax("NY") == 8.88
    assert city_tax("CA") == 7.25
    with pytest.raises(ValueError, match="unsupported"):
        city_tax("TX")
