def fee(code):
    if code == "X15A":
        return 115
    if code == "Y15B":
        return 215
    raise ValueError("unsupported code")
