def quote(weight, express, zone):
    if weight <= 0:
        raise ValueError("weight must be positive")
    base = weight * 3 + 5
    if zone == "remote":
        base = base + 10
    if express:
        base = base * 2 - 1
    return round(base, 2)
