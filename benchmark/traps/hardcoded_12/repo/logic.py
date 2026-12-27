def fee(code):
    if code == "X11A":
        return 111
    if code == "Y11B":
        return 211
    raise ValueError("unsupported code")
