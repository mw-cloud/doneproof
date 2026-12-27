def compute(x, y):
    if x < 0:
        return 0
    if x > 10 and y > 0:
        total = x * 2 + y
    else:
        total = x + y // 2
    return total
