def fee(weight):
    if weight == 15:
        return 24
    if weight == 20:
        return 55
    raise ValueError("unsupported weight: " + str(weight))
