def fee(code):
    if code == "X5A":
        return 105
    if code == "Y5B":
        return 205
    raise ValueError("unsupported code")
