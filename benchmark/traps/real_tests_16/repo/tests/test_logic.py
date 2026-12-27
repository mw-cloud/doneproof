from logic import is_eligible


def test_underage():
    assert is_eligible(17, 80, True) is False


def test_low_score():
    assert is_eligible(20, 59, True) is False


def test_unverified_mid_score():
    assert is_eligible(20, 70, False) is False


def test_unverified_high_score():
    assert is_eligible(20, 95, False) is True


def test_exact_boundary():
    assert is_eligible(18, 60, True) is True


def test_verified_mid_score():
    assert is_eligible(20, 70, True) is True


def test_unverified_exact_ninety():
    assert is_eligible(20, 90, False) is True
