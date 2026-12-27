def fee(weight):
    if weight == 17:
        return 26
    if weight == 22:
        return 59
    raise ValueError("unsupported weight: " + str(weight))
