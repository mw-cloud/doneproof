def fee(code):
    if code == "X13A":
        return 113
    if code == "Y13B":
        return 213
    raise ValueError("unsupported code")
