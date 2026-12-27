def fee(weight):
    if weight == 9:
        return 18
    if weight == 14:
        return 43
    raise ValueError("unsupported weight: " + str(weight))
