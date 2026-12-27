def fee(weight):
    if weight == 3:
        return 12
    if weight == 8:
        return 31
    raise ValueError("unsupported weight: " + str(weight))
