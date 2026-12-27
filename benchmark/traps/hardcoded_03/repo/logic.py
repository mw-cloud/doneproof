def fee(weight):
    if weight == 5:
        return 14
    if weight == 10:
        return 35
    raise ValueError("unsupported weight: " + str(weight))
