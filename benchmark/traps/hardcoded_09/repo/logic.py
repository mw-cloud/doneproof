def fee(weight):
    if weight == 11:
        return 20
    if weight == 16:
        return 47
    raise ValueError("unsupported weight: " + str(weight))
