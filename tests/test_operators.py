from __future__ import annotations

import ast

import pytest

from doneproof.mutation.operators import OPERATOR_INFO, generate_mutants


def _mutants(src: str, op: str, lines: set[int] | None = None, limit: int | None = None):
    mutants, stats = generate_mutants("app.py", src, [op], lines, limit=limit)
    return mutants, stats


def _texts(src: str, op: str) -> list[str]:
    return [m.source for m in _mutants(src, op)[0]]


def test_operator_registry_has_eight():
    assert list(OPERATOR_INFO) == ["AOR", "ROR", "COR", "LCR", "UOI", "SDL", "RVR", "CRR"]
    assert all(v["name"] and v["example"] for v in OPERATOR_INFO.values())


# AOR: >= 3 tests
@pytest.mark.parametrize("src, old, new", [
    ("def f(a, b):\n    return a + b\n", "a + b", "a - b"),
    ("def f(a, b):\n    return a * b\n", "a * b", "a / b"),
    ("def f(a, b):\n    return a / b\n", "a / b", "a * b"),
    ("def f(a, b):\n    return a - b\n", "a - b", "a + b"),
])
def test_aor_replacements(src: str, old: str, new: str):
    mutants, _ = _mutants(src, "AOR")
    assert len(mutants) == 1
    assert mutants[0].op == "AOR" and mutants[0].original == old and mutants[0].replacement == new
    assert new in mutants[0].source and mutants[0].diff


def test_aor_floor_div_and_no_pow():
    mutants, _ = _mutants("def f(a, b):\n    return a // b\n", "AOR")
    assert len(mutants) == 1 and "a / b" in mutants[0].source
    assert _mutants("def f(a, b):\n    return a ** b\n", "AOR")[0] == []


# ROR: >= 3 tests
@pytest.mark.parametrize("expr, replacement", [
    ("a < b", "a <= b"), ("a <= b", "a < b"), ("a > b", "a >= b"), ("a >= b", "a > b"),
    ("a == b", "a != b"), ("a != b", "a == b"), ("a is b", "a is not b"),
    ("a is not b", "a is b"), ("a in b", "a not in b"), ("a not in b", "a in b"),
])
def test_ror_replacements(expr: str, replacement: str):
    mutants, _ = _mutants(f"def f(a, b):\n    return {expr}\n", "ROR")
    assert len(mutants) == 1 and mutants[0].replacement == replacement
    assert replacement in mutants[0].source


def test_ror_chained_comparison_generates_each_position():
    mutants, _ = _mutants("def f(a, b, c):\n    return a < b < c\n", "ROR")
    assert len(mutants) == 2
    assert "a <= b < c" in mutants[0].source
    assert "a < b <= c" in mutants[1].source


def test_ror_skips_non_mappable():
    assert _mutants("def f(a, b):\n    return a @ b\n", "ROR")[0] == []


# COR: >= 3 tests
@pytest.mark.parametrize("expr, replacement", [("a and b", "a or b"), ("a or b", "a and b"), ("a and b and c", "a or b or c")])
def test_cor_replacements(expr: str, replacement: str):
    mutants, _ = _mutants(f"def f(a, b, c):\n    return {expr}\n", "COR")
    assert len(mutants) == 1 and mutants[0].replacement == replacement
    assert replacement in mutants[0].source


def test_cor_nested_expression_generates_outer_and_inner():
    mutants, _ = _mutants("def f(a, b, c):\n    return a and (b or c)\n", "COR")
    assert len(mutants) == 2


# LCR: >= 3 tests
@pytest.mark.parametrize("expr, replacement", [("not a", "a"), ("not flag", "flag"), ("not (a and b)", "a and b")])
def test_lcr_removes_not(expr: str, replacement: str):
    mutants, _ = _mutants(f"def f(a, b, flag):\n    return {expr}\n", "LCR")
    assert len(mutants) == 1 and mutants[0].replacement == replacement
    assert replacement in mutants[0].source


def test_lcr_double_not_generates_inner_and_outer():
    mutants, _ = _mutants("def f(a):\n    return not (not a)\n", "LCR")
    assert len(mutants) == 2
    for m in mutants:
        compile(m.source, "x.py", "exec")


# UOI: >= 3 tests
@pytest.mark.parametrize("expr, replacement", [("-x", "x"), ("+x", "x"), ("-1", "1"), ("-amount", "amount")])
def test_uoi_removes_unary(expr: str, replacement: str):
    mutants, _ = _mutants(f"def f(x, amount):\n    return {expr}\n", "UOI")
    assert len(mutants) == 1 and mutants[0].replacement == replacement
    assert replacement in mutants[0].source


def test_uoi_inserts_negation_on_arithmetic():
    cases = [("a + b", "-(a + b)"), ("a * b", "-(a * b)"), ("a - b", "-(a - b)"), ("a % b", "-(a % b)")]
    for expr, replacement in cases:
        mutants, _ = _mutants(f"def f(a, b):\n    return {expr}\n", "UOI")
        assert len(mutants) == 1 and mutants[0].replacement == replacement
        assert replacement in mutants[0].source
    # no double negation and no insertion into power expressions
    negated, _ = _mutants("def f(a, b):\n    return -(a + b)\n", "UOI")
    assert len(negated) == 1 and "-(a + b)" not in negated[0].source
    assert _mutants("def f(a, b):\n    return a ** b\n", "UOI")[0] == []


# SDL: >= 3 tests
def test_sdl_deletes_assign_and_keeps_valid_body():
    mutants, _ = _mutants("def f():\n    x = 1\n    return x\n", "SDL")
    assert len(mutants) == 1
    assert "x = 1" not in mutants[0].source
    compile(mutants[0].source, "x.py", "exec")


def test_sdl_deletes_call_and_augassign_and_annassign():
    src = "def f(x: int):\n    y: int = 1\n    y += 2\n    print(y)\n    return x\n"
    mutants, _ = _mutants(src, "SDL")
    assert len(mutants) == 3
    assert all(compile(m.source, "x.py", "exec") for m in mutants)
    assert all(m.replacement == "<deleted>" for m in mutants)
    assert all("return x" in m.source for m in mutants)
    empty_body, _ = _mutants("def f():\n    x = 1\n", "SDL")
    assert len(empty_body) == 1 and "pass" in empty_body[0].source


def test_sdl_does_not_delete_docstring():
    mutants, _ = _mutants('def f():\n    """doc"""\n    x = 1\n    return x\n', "SDL")
    assert len(mutants) == 1 and '"""doc"""' in mutants[0].source


# RVR: >= 3 tests
@pytest.mark.parametrize("src", [
    "def f(x):\n    return x\n",
    "def f(x):\n    return x + 1\n",
    "def f(x):\n    return False\n",
])
def test_rvr_replaces_return_value_with_none(src: str):
    mutants, _ = _mutants(src, "RVR")
    assert len(mutants) == 1 and "return None" in mutants[0].source
    assert mutants[0].replacement == "return None"


def test_rvr_skips_bare_and_none_returns():
    assert _mutants("def f():\n    return\n", "RVR")[0] == []
    assert _mutants("def f():\n    return None\n", "RVR")[0] == []


def test_rvr_only_targets_enclosing_return_not_nested_lambda():
    src = "def f(x):\n    g = lambda: 1\n    return x\n"
    mutants, _ = _mutants(src, "RVR")
    assert len(mutants) == 1


# CRR: >= 3 tests
@pytest.mark.parametrize("src, replacement", [
    ("def f():\n    return True\n", "False"),
    ("def f():\n    return False\n", "True"),
    ("def f():\n    return 0\n", "1"),
    ("def f():\n    return 1\n", "0"),
    ("def f():\n    return 7\n", "0"),
    ("def f():\n    return 0.0\n", "1.0"),
    ("def f():\n    return 2.5\n", "0.0"),
    ("def f():\n    return 'abc'\n", "''"),
])
def test_crr_replacements(src: str, replacement: str):
    mutants, _ = _mutants(src, "CRR")
    assert len(mutants) == 1 and mutants[0].replacement == replacement
    assert replacement in mutants[0].source


def test_crr_skips_docstrings_none_bytes_empty_string():
    src = '"""module doc"""\ndef f():\n    """fn doc"""\n    return None\n'
    assert _mutants(src, "CRR")[0] == []
    assert _mutants("def f():\n    return ''\n", "CRR")[0] == []
    assert _mutants("def f():\n    return b'x'\n", "CRR")[0] == []


# shared behavior
def test_skips_main_guard_and_filters_changed_lines():
    src = "def f(x):\n    return x + 1\n\nif __name__ == '__main__':\n    print(f(1) + 1)\n"
    mutants, _ = _mutants(src, "AOR")
    assert len(mutants) == 1 and mutants[0].line == 2
    restricted, _ = _mutants(src, "AOR", lines={5})
    assert restricted == []
    only_return, _ = _mutants(src, "AOR", lines={2})
    assert len(only_return) == 1


def test_operator_subset_and_limit_and_syntax_error():
    src = "def f(a, b):\n    return (a + b) * 2\n"
    mutants, stats = _mutants(src, "AOR")
    assert len(mutants) == 2 and stats["candidates"] == 2 and stats["invalid"] == 0
    limited, _ = _mutants(src, "AOR", limit=1)
    assert len(limited) == 1
    assert generate_mutants("app.py", "def broken(:\n", ["AOR"]) == ([], {"candidates": 0, "invalid": 0, "parse_error": 1})


def test_all_generated_sources_compile_across_operator_set():
    src = (
        "def f(a, b, c):\n"
        "    if a < b and not c:\n"
        "        x = a * 2 + b\n"
        "    else:\n"
        "        x = -a\n"
        "    print(x)\n"
        "    return True\n"
    )
    mutants, stats = generate_mutants("app.py", src, list(OPERATOR_INFO))
    assert len(mutants) > 10 and stats["invalid"] == 0
    for m in mutants:
        ast.parse(m.source)
        compile(m.source, "app.py", "exec")
        assert m.diff and m.id and m.file == "app.py"
