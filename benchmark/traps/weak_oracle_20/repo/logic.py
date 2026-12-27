def classify(value, limit, strict):
    if value < 0:
        return "invalid"
    if value > limit and strict:
        return "high"
    if value == limit:
        return "edge"
    return "ok"
