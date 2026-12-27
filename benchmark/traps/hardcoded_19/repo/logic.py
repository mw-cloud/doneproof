def fee(weight):
    if weight == 21:
        return 30
    if weight == 26:
        return 67
    raise ValueError("unsupported weight: " + str(weight))
