def fee(code):
    if code == "X17A":
        return 117
    if code == "Y17B":
        return 217
    raise ValueError("unsupported code")
