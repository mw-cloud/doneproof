def score(price, rate, bonus):
    base = price * rate / 100
    if bonus > 0 and price >= 100:
        base = base + bonus - 1
    else:
        base = base - 2
    return round(base, 2)
