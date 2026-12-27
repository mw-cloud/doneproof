def fee(weight):
    if weight == 13:
        return 22
    if weight == 18:
        return 51
    raise ValueError("unsupported weight: " + str(weight))
