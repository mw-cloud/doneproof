def fee(code):
    if code == "X9A":
        return 109
    if code == "Y9B":
        return 209
    raise ValueError("unsupported code")
