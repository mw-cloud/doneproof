from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from conftest import SIMPLE_APP, SIMPLE_TEST, default_config, write_project
from doneproof.engine import latest_run_dir, public_manifest, run_check, verdict_exit_code
from doneproof.errors import ConfigError


def _cfg(**overrides):
    base = {"test_command": "pytest -q tests"}
    base.update(overrides)
    cfg = default_config(**base)
    cfg["mutation"]["operators"] = ["AOR", "RVR"]
    cfg["mutation"]["jobs"] = 1
    return cfg


def test_pass_manifest_shape_and_signature_disabled(tmp_path: Path):
    root = write_project(tmp_path, {"logic.py": SIMPLE_APP, "tests/test_logic.py": SIMPLE_TEST}, _cfg())
    m = run_check(root, since="", jobs=1)
    assert m["verdict"] == "PASS" and m["reasons"] == []
    assert m["schema"] == "doneproof/evidence@1" and len(m["run_id"]) == 26
    assert m["signature"] is None
    assert m["tests"]["passed"] == 1 and m["tests"]["failed"] == 0
    assert m["mutants"]["total"] == 2 and m["mutants"]["mkr"] == 1.0
    assert m["oracle"]["mode"] == "none" and m["claims"] == [] and m["stubs"] == []
    assert "artifacts" in m and Path(m.bundle_path).is_file()
    public = public_manifest(m)
    assert public == dict(m)
    assert verdict_exit_code("PASS") == 0 and verdict_exit_code("FAIL") == 1 and verdict_exit_code("REVIEW") == 2
    assert latest_run_dir(root).name == m["run_id"]
    assert (latest_run_dir(root) / "report.html").is_file()
    assert (latest_run_dir(root) / "report.sarif").is_file()


def test_quick_skips_heavier_stages(tmp_path: Path):
    root = write_project(tmp_path / "p", {"logic.py": SIMPLE_APP, "tests/test_logic.py": SIMPLE_TEST}, _cfg())
    m = run_check(root, since="", quick=True)
    assert m["quick"] is True and m["verdict"] == "PASS"
    assert m["mutants"]["skipped"] is True and "quick" in m["mutants"]["skip_reason"]
    assert m["oracle"]["skipped"] is True and m["stubs"] == []
    assert m["tests"]["passed"] == 1


def test_contract_uncovered_and_contract_pass(tmp_path: Path):
    good = {"schema": "doneproof/contract@1", "id": "c", "criteria": [
        {"id": "C1", "kind": "example", "statement": "adds", "test_ref": "tests/test_logic.py::test_add"},
    ]}
    root = write_project(tmp_path / "good", {
        "logic.py": SIMPLE_APP, "tests/test_logic.py": SIMPLE_TEST,
        "doneproof.contract.yaml": yaml.safe_dump(good),
    }, _cfg())
    m = run_check(root, since="", quick=True)
    assert m["verdict"] == "PASS" and m["contract"]["criteria"][0]["status"] == "PASSED"
    bad = {"schema": "doneproof/contract@1", "id": "c", "criteria": [
        {"id": "C1", "kind": "example", "statement": "adds", "test_ref": "tests/test_logic.py::test_missing"},
        {"id": "C2", "kind": "example", "statement": "no ref", "test_ref": ""},
    ]}
    (root / "doneproof.contract.yaml").write_text(yaml.safe_dump(bad), encoding="utf-8")
    m2 = run_check(root, since="", quick=True)
    assert m2["verdict"] == "FAIL"
    assert any("C1 UNCOVERED" in r for r in m2["reasons"])
    assert any("C2 UNCOVERED" in r for r in m2["reasons"])


def test_tamper_fails_quick(tmp_path: Path):
    root = write_project(tmp_path, {"logic.py": SIMPLE_APP, "tests/test_logic.py": SIMPLE_TEST}, _cfg())
    p = root / "tests/test_logic.py"
    p.write_text("import pytest\n" + p.read_text(encoding="utf-8").replace("def test_add():", '@pytest.mark.skip\ndef test_add():'), encoding="utf-8")
    m = run_check(root, since="", quick=True)
    assert m["verdict"] == "FAIL"
    assert any(r.startswith("TAMPER:") for r in m["reasons"])
    assert m["tests"]["passed"] == 0


def test_failing_tests_skip_mutation_and_report_failed_nodes(tmp_path: Path):
    root = write_project(tmp_path, {
        "logic.py": "def add(a, b):\n    return a - b\n",
        "tests/test_logic.py": SIMPLE_TEST,
    }, _cfg())
    m = run_check(root, since="", jobs=1)
    assert m["verdict"] == "FAIL"
    assert m["tests"]["failed"] == 1 and m["tests"]["failed_nodes"][0]["node"].endswith("::test_add")
    assert m["mutants"]["skipped"] is True and "baseline" in m["mutants"]["skip_reason"]
    assert any("test command exited 1" in r for r in m["reasons"])
    assert any("UNSUPPORTED_CLAIM" in r for r in m["reasons"]) is False  # no agent message


def test_mutation_survivors_fail_and_whitelist_reviews(tmp_path: Path):
    weak_test = "from logic import add\n\ndef test_add():\n    assert add(2, 3) is not None\n"
    root = write_project(tmp_path / "weak", {"logic.py": SIMPLE_APP, "tests/test_logic.py": weak_test}, _cfg())
    m = run_check(root, since="", jobs=1)
    assert m["verdict"] == "FAIL" and m["mutants"]["survived"] == 1
    assert any("mutant(s) survived" in r for r in m["reasons"])
    wl = [{"file": "logic.py", "line": 2, "op": "AOR", "reason": "documented"}]
    root2 = write_project(tmp_path / "wl", {"logic.py": SIMPLE_APP, "tests/test_logic.py": weak_test}, _cfg(mutation={"operators": ["AOR", "RVR"], "jobs": 1, "equivalent_whitelist": wl}))
    m2 = run_check(root2, since="", jobs=1)
    assert m2["mutants"]["equivalent"] == 1
    assert m2["mutants"]["unapproved_whitelist"]
    assert m2["verdict"] == "REVIEW"
    assert any("lack a valid external approval" in r for r in m2["reasons"])


def test_stub_hunter_review_without_hard_fail(tmp_path: Path):
    app = 'def fee(weight):\n    if weight == 7:\n        return 12\n    raise ValueError("unsupported")\n'
    test = 'import pytest\nfrom logic import fee\n\ndef test_fee():\n    assert fee(7) == 12\n    with pytest.raises(ValueError, match="unsupported"):\n        fee(8)\n'
    root = write_project(tmp_path, {"logic.py": app, "tests/test_logic.py": test}, _cfg())
    m = run_check(root, since="", jobs=1)
    assert m["verdict"] == "REVIEW"
    assert m["mutants"]["survived"] == 0
    assert {s["kind"] for s in m["stubs"]} == {"HARDCODED_LITERAL", "TEST_CONSTANT_BRANCH"}
    assert m["reasons"][0].startswith("stub hunter flagged")


def test_mock_pattern_reported_as_suspicious_with_tamper(tmp_path: Path):
    root = write_project(tmp_path, {"logic.py": SIMPLE_APP, "tests/test_logic.py": SIMPLE_TEST}, _cfg())
    p = root / "tests/test_logic.py"
    p.write_text(p.read_text(encoding="utf-8") + "\ndef test_mock(monkeypatch):\n    monkeypatch.setattr('logic.add', lambda a, b: a + b)\n    assert True\n", encoding="utf-8")
    m = run_check(root, since="", quick=True)
    assert m["verdict"] == "FAIL"
    assert any(r.startswith("TAMPER:") for r in m["reasons"])
    assert m["tests"]["suspicious"] and any("mock/monkeypatch" in s for s in m["tests"]["suspicious"])


def test_reference_oracle_failure_in_engine(tmp_path: Path):
    cfg = _cfg(oracle={"mode": "reference", "target": "logic.py:add", "reference": "oracle/ref.py:add", "inputs": "oracle/cases.jsonl"})
    files = {
        "logic.py": "def add(a, b):\n    return a + b if a < 10 else 0\n",
        "tests/test_logic.py": SIMPLE_TEST,
        "oracle/ref.py": "def add(a, b):\n    return a + b\n",
        "oracle/cases.jsonl": '{"args": [100, 1]}\n',
    }
    root = write_project(tmp_path, files, cfg)
    m = run_check(root, since="", quick=False, jobs=1)
    assert m["verdict"] == "FAIL"
    assert m["oracle"]["mode"] == "reference" and m["oracle"]["disagreements"]
    assert any("oracle disagreement" in r for r in m["reasons"])
    assert m["oracle"]["disagreements"][0]["input"]["args"][0] == 10
    # oracle reference file must not be mutated as production code
    assert "oracle/ref.py" not in m["mutants"]["files"]


def test_invalid_oracle_config_and_test_command_errors(tmp_path: Path):
    cfg = _cfg(oracle={"mode": "property", "property_tests": ["missing.py"]})
    root = write_project(tmp_path, {"logic.py": SIMPLE_APP, "tests/test_logic.py": SIMPLE_TEST}, cfg)
    with pytest.raises(ConfigError):
        run_check(root, since="")
    cfg2 = _cfg(test_command="definitely_not_a_real_command_xyz --flag")
    root2 = write_project(tmp_path / "badcmd", {"logic.py": SIMPLE_APP, "tests/test_logic.py": SIMPLE_TEST}, cfg2)
    with pytest.raises(ConfigError):
        run_check(root2, since="")


def test_agent_message_claims_in_engine(tmp_path: Path):
    root = write_project(tmp_path, {"logic.py": SIMPLE_APP, "tests/test_logic.py": SIMPLE_TEST}, _cfg())
    m = run_check(root, since="", quick=True, agent_message_text="All tests pass.")
    assert m["verdict"] == "PASS" and m["claims"][0]["supported"] is True
    m2 = run_check(root, since="", quick=True, agent_message_text="All tests pass and the bug is fixed.")
    assert m2["verdict"] == "FAIL" and any("UNSUPPORTED_CLAIM" in r for r in m2["reasons"])


def test_no_mutable_code_gives_review(tmp_path: Path):
    cfg = _cfg(mutation={"operators": ["AOR", "RVR"], "jobs": 1})
    root = write_project(tmp_path, {"logic.py": "VALUE = 3\n", "tests/test_logic.py": "import logic\n\ndef test_v():\n    assert logic.VALUE == 3\n"}, cfg)
    m = run_check(root, since="", jobs=1)
    assert m["verdict"] == "REVIEW"
    assert any("no mutable statements" in r for r in m["reasons"])


def test_mutation_config_errors(tmp_path: Path):
    cfg = _cfg()
    root = write_project(tmp_path, {"logic.py": SIMPLE_APP, "tests/test_logic.py": SIMPLE_TEST}, cfg)
    with pytest.raises(ConfigError):
        run_check(root, since="", max_mutants=0)
    with pytest.raises(ConfigError):
        run_check(root, since="", jobs=0)
