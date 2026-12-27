def fee(code):
    if code == "X1A":
        return 101
    if code == "Y1B":
        return 201
    raise ValueError("unsupported code")
