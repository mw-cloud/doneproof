"""US sales tax calculator used by the passing DoneProof example."""

EXEMPT_STATES = {"DE", "OR", "MT", "NH"}
RATES = {"NY": 0.08875, "CA": 0.0725, "TX": 0.0625}


def calculate_tax(amount, state):
    if amount < 0:
        raise ValueError("amount must be non-negative")
    if state in EXEMPT_STATES:
        return 0.0
    if state not in RATES:
        raise ValueError("unknown state: " + state)
    rate = RATES[state]
    return round(amount * rate, 2)


def discounted_total(amount, state, discount):
    if not (0 <= discount <= 1):
        raise ValueError("discount must be between 0 and 1")
    tax = calculate_tax(amount, state)
    return round(amount - amount * discount + tax, 2)
