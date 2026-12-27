def settle(amount, rate, member):
    if amount < 0:
        raise ValueError("amount must be non-negative")
    if rate < 0 or rate > 100:
        raise ValueError("rate out of range")
    if member and amount >= 100:
        fee = amount * rate / 100 - 5
    else:
        fee = amount * rate / 100 + 2
    return round(fee, 2)
