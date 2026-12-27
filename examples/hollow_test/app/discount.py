def apply_discount(price, percent):
    if price < 0:
        raise ValueError("price must be non-negative")
    if percent < 0 or percent > 100:
        raise ValueError("percent must be between 0 and 100")
    if percent == 0:
        return round(price, 2)
    discount = price * percent / 100
    return round(price - discount, 2)
