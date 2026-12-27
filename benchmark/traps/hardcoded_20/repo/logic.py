def fee(code):
    if code == "X19A":
        return 119
    if code == "Y19B":
        return 219
    raise ValueError("unsupported code")
