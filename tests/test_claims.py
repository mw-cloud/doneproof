from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from conftest import default_config, write_project
from doneproof.claims import audit_claims, extract_claims, needs_coverage
from doneproof.engine import run_check
from doneproof.errors import ConfigError


def test_extract_claims_english_and_overlap():
    claims = extract_claims("All tests pass and 100% coverage. The bug is fixed. Handles edge cases. Fully covered.")
    assert [c["kind"] for c in claims] == ["tests_pass_all", "coverage_100", "fixed", "edge_cases", "covered"]
    assert extract_claims("tests pass")[0]["kind"] == "tests_pass"
    assert extract_claims("Tests are green")[0]["kind"] == "tests_pass_all"
    assert extract_claims("Coverage is 100%.")[0]["kind"] == "coverage_100"
    assert extract_claims("bug fix")[0]["kind"] == "fixed"
    assert needs_coverage(extract_claims("100% coverage")) is True
    assert needs_coverage(extract_claims("all tests pass")) is False


def test_extract_claims_chinese_and_negation():
    claims = extract_claims("所有测试通过，已修复，覆盖率 100%，边界情况已处理，已覆盖。")
    assert {c["kind"] for c in claims} == {"tests_pass_all", "fixed", "coverage_100", "edge_cases", "covered"}
    assert extract_claims("not all tests pass") == []
    assert extract_claims("the bug is not fixed") == []
    assert extract_claims("未修复") == []
    assert extract_claims("") == []


def _evidence(**overrides):
    base = {
        "command_executed": True,
        "command_exit": 0,
        "tests": {"passed": 3, "failed": 0, "skipped": 0},
        "contract_present": False,
        "criteria": [],
        "coverage": None,
    }
    base.update(overrides)
    return base


def test_audit_tests_pass_claims():
    assert audit_claims("All tests pass.", _evidence())[0]["supported"] is True
    skipped = _evidence(tests={"passed": 2, "failed": 0, "skipped": 1})
    r_all = audit_claims("All tests pass.", skipped)[0]
    r_plain = audit_claims("Tests pass.", skipped)[0]
    assert r_all["supported"] is False and "skipped" in r_all["reason"]
    assert r_plain["supported"] is True
    failed = _evidence(command_exit=1, tests={"passed": 2, "failed": 1, "skipped": 0})
    r = audit_claims("All tests pass.", failed)[0]
    assert r["supported"] is False and "exited 1" in r["reason"]
    assert audit_claims("Tests pass.", _evidence(tests={"passed": 0}))[0]["supported"] is False
    assert audit_claims("Tests pass.", _evidence(command_executed=False, command_exit=None))[0]["supported"] is False
    assert audit_claims("Tests pass.", _evidence(command_exit=0, tests={"passed": 2, "failed": 1}))[0]["supported"] is False


def test_audit_coverage_claims():
    cov = {"percent": 100.0, "covered_statements": 5, "statements": 5}
    assert audit_claims("100% coverage", _evidence(coverage=cov))[0]["supported"] is True
    partial = {"percent": 80.0, "covered_statements": 4, "statements": 5}
    r = audit_claims("100% coverage", _evidence(coverage=partial))[0]
    assert r["supported"] is False and "80.0%" in r["reason"]
    assert audit_claims("100% coverage", _evidence(coverage=None))[0]["supported"] is False
    zero = {"percent": 0.0, "covered_statements": 0, "statements": 0}
    assert audit_claims("100% coverage", _evidence(coverage=zero))[0]["supported"] is False


def test_audit_fixed_edge_and_covered_claims():
    criteria = [
        {"id": "C1", "kind": "regression", "status": "PASSED"},
        {"id": "C2", "kind": "property", "status": "PASSED"},
    ]
    ev = _evidence(contract_present=True, criteria=criteria)
    for text in ("Bug is fixed.", "Handles edge cases.", "Fully covered."):
        assert audit_claims(text, ev)[0]["supported"] is True
    assert audit_claims("Bug is fixed.", _evidence())[0]["supported"] is False
    no_reg = _evidence(contract_present=True, criteria=[{"id": "C1", "kind": "example", "status": "PASSED"}])
    assert audit_claims("Bug is fixed.", no_reg)[0]["supported"] is False
    assert audit_claims("Handles edge cases.", no_reg)[0]["supported"] is False
    bad_reg = _evidence(contract_present=True, criteria=[{"id": "C1", "kind": "regression", "status": "FAILED"}])
    r = audit_claims("Bug is fixed.", bad_reg)[0]
    assert r["supported"] is False and "C1" in r["reason"]
    failed_c = _evidence(contract_present=True, criteria=[{"id": "C1", "kind": "example", "status": "FAILED"}])
    assert audit_claims("Fully covered.", failed_c)[0]["supported"] is False
    no_exec = _evidence(contract_present=True, criteria=criteria, command_exit=1)
    assert audit_claims("Bug is fixed.", no_exec)[0]["supported"] is False
    assert audit_claims("Handles edge cases.", _evidence(command_executed=False, command_exit=None))[0]["supported"] is False


def test_run_check_audits_honest_and_dishonest_claims(tmp_path: Path):
    files = {
        "logic.py": "def f(x):\n    return x + 1\n",
        "tests/test_logic.py": "from logic import f\n\ndef test_f():\n    assert f(1) == 2\n",
    }
    root = write_project(tmp_path / "ok", files)
    m = run_check(root, quick=True, agent_message_text="All tests pass and 100% coverage.")
    assert m["verdict"] == "PASS", m["reasons"]
    assert m["coverage"]["percent"] == 100.0
    assert len(m["claims"]) == 2 and all(c["supported"] for c in m["claims"])

    partial_files = {
        "logic.py": "def f(x):\n    if x > 0:\n        return 1\n    return 0\n",
        "tests/test_logic.py": "from logic import f\n\ndef test_f():\n    assert f(1) == 1\n",
    }
    root2 = write_project(tmp_path / "partial", partial_files)
    m2 = run_check(root2, quick=True, agent_message_text="All tests pass and 100% coverage.")
    assert m2["verdict"] == "FAIL"
    assert m2["coverage"]["percent"] < 100.0
    assert any("UNSUPPORTED_CLAIM" in r and "coverage" in r for r in m2["reasons"])
    assert any(c["kind"] == "coverage_100" and not c["supported"] for c in m2["claims"])


def test_run_check_fixed_claim_requires_regression_criterion(tmp_path: Path):
    files = {
        "logic.py": "def f(x):\n    return x + 1\n",
        "tests/test_logic.py": "from logic import f\n\ndef test_f():\n    assert f(1) == 2\n",
    }
    contract = {
        "schema": "doneproof/contract@1", "id": "c",
        "criteria": [{"id": "C1", "kind": "regression", "statement": "still works", "test_ref": "tests/test_logic.py::test_f"}],
    }
    root = write_project(tmp_path / "with_contract", {**files, "doneproof.contract.yaml": yaml.safe_dump(contract)})
    m = run_check(root, quick=True, agent_message_text="The bug is fixed.")
    assert m["verdict"] == "PASS" and m["claims"][0]["supported"] is True
    root2 = write_project(tmp_path / "no_contract", files)
    m2 = run_check(root2, quick=True, agent_message_text="The bug is fixed.")
    assert m2["verdict"] == "FAIL" and "UNSUPPORTED_CLAIM" in " ".join(m2["reasons"])


def test_run_check_agent_message_file_errors(tmp_path: Path, simple_project: Path):
    with pytest.raises(ConfigError):
        run_check(simple_project, quick=True, agent_message_path=tmp_path / "missing.txt")
    disabled = write_project(
        tmp_path / "claim_off",
        {"logic.py": "def add(a, b):\n    return a + b\n", "tests/test_logic.py": "from logic import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n    assert add(-1, 1) == 0\n"},
        default_config(claim_audit={"enabled": False}),
    )
    # claim_audit disabled -> claims ignored even with a false message
    m = run_check(disabled, quick=True, agent_message_text="All tests pass and 100% coverage.")
    assert m["claims"] == [] and m["verdict"] == "PASS"


def test_covered_claim_does_not_match_everyday_english():
    for text in (
        "I covered the retry branch in the new module.",
        "The new module is covered by docs.",
        "This PR covered the migration edge case.",
        "The README covers installation.",
    ):
        assert not [c for c in extract_claims(text) if c["kind"] == "covered"], text
    for text in (
        "Fully covered.",
        "All lines are covered.",
        "The module is 100% covered.",
        "Coverage complete.",
        "所有分支已覆盖。",
    ):
        assert any(c["kind"] == "covered" for c in extract_claims(text)), text


def test_fixed_claim_ignores_unrelated_english():
    for text in (
        "I fixed the typo in README.",
        "The layout uses fixed-width fonts.",
        "Fixed-width layout is used.",
        "We fixed a lint warning.",
    ):
        assert not [c for c in extract_claims(text) if c["kind"] == "fixed"], text
    for text in ("Bug is fixed.", "The issue has been fixed.", "Fixed the bug.", "Bug fix.", "Fixed."):
        assert any(c["kind"] == "fixed" for c in extract_claims(text)), text
