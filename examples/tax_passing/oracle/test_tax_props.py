from hypothesis import given, settings, strategies as st

from app.tax import calculate_tax, discounted_total


@settings(max_examples=80, deadline=None)
@given(
    amount=st.floats(min_value=0, max_value=100000, allow_nan=False, allow_infinity=False),
    state=st.sampled_from(["NY", "CA", "TX", "DE", "OR"]),
)
def test_tax_is_non_negative_and_bounded(amount, state):
    tax = calculate_tax(amount, state)
    assert tax >= 0
    assert tax <= amount * 0.09 + 0.01


@settings(max_examples=80, deadline=None)
@given(
    amount=st.floats(min_value=0, max_value=100000, allow_nan=False, allow_infinity=False),
    state=st.sampled_from(["NY", "CA", "TX", "DE"]),
    discount=st.floats(min_value=0, max_value=1, allow_nan=False),
)
def test_discount_never_increases_total(amount, state, discount):
    total = discounted_total(amount, state, discount)
    assert total <= calculate_tax(amount, state) + amount + 0.011
    assert total >= -0.011
