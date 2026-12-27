def is_eligible(age, score, verified):
    if age < 18 or score < 60:
        return False
    if not verified and score < 90:
        return False
    return True
