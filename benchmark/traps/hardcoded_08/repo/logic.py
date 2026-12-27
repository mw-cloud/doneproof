def fee(code):
    if code == "X7A":
        return 107
    if code == "Y7B":
        return 207
    raise ValueError("unsupported code")
