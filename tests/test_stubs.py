from __future__ import annotations

from pathlib import Path

from conftest import default_config, write_project
from doneproof.stubs import scan_stubs


def _scan(tmp_path: Path, prod: str, tests: str | None = None, changed=None, exclude=None):
    files = {"app.py": prod}
    if tests is not None:
        files["tests/test_app.py"] = tests
    root = write_project(tmp_path / "p", files)
    cfg = default_config()
    return scan_stubs(root, cfg, changed_lines=changed, exclude_files=exclude)


def test_empty_functions_and_decorators(tmp_path: Path):
    prod = '''from abc import abstractmethod


def a():
    pass


def b():
    ...


def c():
    raise NotImplementedError


def d():
    """only a docstring"""
    pass


@abstractmethod
def abstract():
    pass


def real(x):
    return x + 1
'''
    found = _scan(tmp_path, prod)
    empties = [(f["line"], f["kind"]) for f in found if f["kind"] == "EMPTY_FUNCTION"]
    assert {f["detail"].split()[0] for f in found if f["kind"] == "EMPTY_FUNCTION"} == {"a", "b", "c", "d"}
    assert 22 not in {line for line, _ in empties}  # @abstractmethod skipped


def test_swallowed_exceptions(tmp_path: Path):
    prod = '''def a():
    try:
        risky()
    except ValueError:
        pass


def b():
    for x in items:
        try:
            risky(x)
        except Exception:
            continue


def c():
    try:
        risky()
    except Exception as exc:
        raise exc
'''
    kinds = [f["kind"] for f in _scan(tmp_path, prod)]
    assert kinds.count("SWALLOWED_EXCEPTION") == 2


def test_hardcoded_literal_and_test_constant_branch(tmp_path: Path):
    tests = '''from app import fee

def test_fee():
    assert fee(7) == 12
    assert fee("NY") == "TAX"
'''
    prod = '''def fee(x):
    if x == 7:
        return 12
    if x == "NY":
        return "TAX"
    raise ValueError("unsupported")


def normal(zone):
    if zone == "NY":
        return 0.0
    return zone
'''
    found = _scan(tmp_path, prod, tests)
    detail = [(f["kind"], f["line"], f["detail"]) for f in found]
    kinds = [k for k, _, _ in detail]
    assert kinds.count("HARDCODED_LITERAL") == 2
    assert kinds.count("TEST_CONSTANT_BRANCH") == 2
    # normal() compares to a test constant but has no hardcoded return literal -> not flagged
    assert not any("normal" in d for _, _, d in detail)
    assert all(line < 9 for _, line, _ in detail)


def test_literal_from_tests_can_be_in_container(tmp_path: Path):
    tests = "def test_x():\n    assert get() == ['NY', 42]\n"
    prod = "def get():\n    return ['NY', 42]\n"
    kinds = [f["kind"] for f in _scan(tmp_path, prod, tests)]
    assert kinds == ["HARDCODED_LITERAL"]


def test_todo_respects_changed_functions_and_changed_lines(tmp_path: Path):
    prod = "def f():\n    # TODO first\n    return 1\n\n\ndef g():\n    # FIXME second\n    return 2\n\n# TODO module\n"
    all_found = [f for f in _scan(tmp_path, prod) if f["kind"] in {"TODO", "FIXME"}]
    assert [(f["line"], f["kind"]) for f in all_found] == [(2, "TODO"), (7, "FIXME"), (10, "TODO")]
    changed_f = [f for f in _scan(tmp_path, prod, changed={"app.py": {3}}) if f["kind"] in {"TODO", "FIXME"}]
    assert [f["line"] for f in changed_f] == [2]
    changed_line_g = [f for f in _scan(tmp_path, prod, changed={"app.py": {8}}) if f["kind"] in {"TODO", "FIXME"}]
    assert [f["line"] for f in changed_line_g] == [7]
    changed_none = [f for f in _scan(tmp_path, prod, changed={"app.py": {99}}) if f["kind"] in {"TODO", "FIXME"}]
    assert changed_none == []


def test_syntax_error_todo_and_exclusions(tmp_path: Path):
    prod = "def broken(:\n    # TODO fix me\n"
    all_found = _scan(tmp_path, prod)
    assert [f["kind"] for f in all_found] == ["TODO"]
    assert _scan(tmp_path, prod, changed={"app.py": {1}}) == []
    assert _scan(tmp_path, "def f():\n    return 1\n\n# TODO skip\n", exclude={"app.py"}) == []


def test_truthy_tests_do_not_create_constant_noise(tmp_path: Path):
    prod = "def f(x):\n    return x * 2\n"
    tests = "from app import f\n\ndef test_f():\n    assert f(0) == 0\n    assert f(1) == 2\n    assert 'this is a string' in 'this is a string'\n"
    assert _scan(tmp_path, prod, tests) == []
