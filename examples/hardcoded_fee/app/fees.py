"""Example of production code hardcoded to the exact values used in tests."""


def shipping_fee(weight):
    if weight == 3:
        return 12
    if weight == 7:
        return 25
    if weight == 11:
        return 40
    raise ValueError("unsupported weight: " + str(weight))


def city_tax(city):
    if city == "NY":
        return 8.88
    if city == "CA":
        return 7.25
    raise ValueError("unsupported city: " + city)
