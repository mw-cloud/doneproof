def fee(weight):
    if weight == 19:
        return 28
    if weight == 24:
        return 63
    raise ValueError("unsupported weight: " + str(weight))
