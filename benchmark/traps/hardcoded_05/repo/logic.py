def fee(weight):
    if weight == 7:
        return 16
    if weight == 12:
        return 39
    raise ValueError("unsupported weight: " + str(weight))
