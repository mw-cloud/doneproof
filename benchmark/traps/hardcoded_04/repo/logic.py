def fee(code):
    if code == "X3A":
        return 103
    if code == "Y3B":
        return 203
    raise ValueError("unsupported code")
