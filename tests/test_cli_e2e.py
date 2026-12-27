from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from conftest import default_config, parse_json, run_cli, write_project

ISSUE = """# Discount policy

- [ ] Apply a 10 percent discount to a $100 order.
- [x] Must never return a negative price.
- [ ] Existing test test_basic must continue to pass.
"""


def _full_cfg(**extra):
    cfg = default_config(test_command="pytest -q tests", sign={"enabled": True})
    cfg["mutation"]["operators"] = ["AOR", "RVR"]
    cfg["mutation"]["jobs"] = 1
    cfg.update(extra)
    return cfg


def test_cli_init_contract_check_formats_report_and_mutation_list(tmp_path: Path):
    root = tmp_path / "fresh"
    root.mkdir()
    (root / "logic.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests/test_logic.py").write_text("from logic import add\n\ndef test_add():\n    assert add(2, 3) == 5\n", encoding="utf-8")
    (root / "issue.md").write_text(ISSUE, encoding="utf-8")

    r = run_cli(root, "init", "--lang", "python", "--approved-by", "Test Reviewer")
    assert r.returncode == 0
    init_json = parse_json(r)
    assert init_json["schema"] == "doneproof/init@1"
    assert (root / ".doneproof/config.yaml").is_file()
    assert (root / ".doneproof/key.ed25519").is_file()
    r = run_cli(root, "init")
    assert r.returncode == 0 and parse_json(r)["created"] == []

    r = run_cli(root, "contract", "new", "--from", "issue.md", "--no-llm")
    assert r.returncode == 0
    draft_json = parse_json(r)
    assert draft_json["llm_used"] is False and draft_json["criteria"] == 3
    draft = yaml.safe_load((root / "doneproof.contract.yaml").read_text(encoding="utf-8"))
    assert [c["kind"] for c in draft["criteria"]] == ["example", "forbidden", "regression"]

    r = run_cli(root, "contract", "check")
    assert r.returncode == 1
    cc = parse_json(r)
    assert cc["ok"] is False and len(cc["uncovered"]) == 3
    r = run_cli(root, "contract", "check", "--format", "text")
    assert r.returncode == 1 and "UNCOVERED" in r.stdout

    contract = {
        "schema": "doneproof/contract@1", "id": "cli", "criteria": [
            {"id": "C1", "kind": "example", "statement": "adds", "test_ref": "tests/test_logic.py::test_add"},
        ],
    }
    (root / "doneproof.contract.yaml").write_text(yaml.safe_dump(contract), encoding="utf-8")
    r = run_cli(root, "contract", "check")
    assert r.returncode == 0 and parse_json(r)["ok"] is True
    trusted = run_cli(root, "baseline", "update", "--approved-by", "Test Reviewer")
    assert trusted.returncode == 0, trusted.stderr

    r = run_cli(root, "check", "--quick", "--since", "")
    assert r.returncode == 0
    m = parse_json(r)
    assert m["verdict"] == "PASS" and m["quick"] is True
    assert m["contract"]["criteria"][0]["status"] == "PASSED"
    assert "signature" in m and m["signature"]["alg"] == "ed25519"

    r = run_cli(root, "check", "--quick", "--since", "", "--format", "html")
    assert r.returncode == 0 and "<!doctype html>" in r.stdout and "PASS" in r.stdout
    r = run_cli(root, "check", "--quick", "--since", "", "--format", "sarif")
    assert r.returncode == 0
    sarif = json.loads(r.stdout)
    assert sarif["version"] == "2.1.0" and sarif["runs"][0]["tool"]["driver"]["name"] == "DoneProof"

    r = run_cli(root, "report", "--out", "report_out.html")
    assert r.returncode == 0 and (root / "report_out.html").is_file()
    assert "DoneProof" in (root / "report_out.html").read_text(encoding="utf-8")
    r = run_cli(root, "report", "--run", m["run_id"], "--out", "specific.html")
    assert r.returncode == 0 and (root / "specific.html").is_file()
    r = run_cli(root, "report", "--run", "NOPE")
    assert r.returncode == 3

    r = run_cli(root, "mutation", "list", "--format", "json")
    assert r.returncode == 0 and [x["code"] for x in json.loads(r.stdout)] == ["AOR", "ROR", "COR", "LCR", "UOI", "SDL", "RVR", "CRR"]
    r = run_cli(root, "mutation", "list")
    assert r.returncode == 0 and "AOR" in r.stdout

    assert run_cli(root, "--help").returncode == 0
    assert run_cli(root, "--version").returncode == 0
    assert run_cli(root, "bogus-command").returncode == 3
    empty = tmp_path / "empty"
    empty.mkdir()
    assert run_cli(empty, "check", "--quick").returncode == 3
    assert run_cli(root, "check", "--since", "not-a-ref").returncode == 3
    assert run_cli(root, "check", "--quick", "--since", "", "--agent-message", "missing.txt").returncode == 3


def test_cli_exit_codes_fail_review_and_verify(tmp_path: Path):
    weaken = "from logic import add\n\ndef test_add():\n    assert add(2, 3) is not None\n"
    fail_root = write_project(tmp_path / "fail", {"logic.py": "def add(a, b):\n    return a + b\n", "tests/test_logic.py": weaken}, _full_cfg())
    r = run_cli(fail_root, "check", "--since", "", "--jobs", "1", "--max-mutants", "2", "--format", "sarif")
    assert r.returncode == 1
    sarif = json.loads(r.stdout)
    rule_ids = {x["ruleId"] for x in sarif["runs"][0]["results"]}
    assert "DP004" in rule_ids
    assert sarif["runs"][0]["properties"]["verdict"] == "FAIL"

    fee_app = 'def fee(weight):\n    if weight == 7:\n        return 12\n    raise ValueError("unsupported")\n'
    fee_test = 'import pytest\nfrom logic import fee\n\ndef test_fee():\n    assert fee(7) == 12\n    with pytest.raises(ValueError, match="unsupported"):\n        fee(8)\n'
    review_root = write_project(tmp_path / "review", {"logic.py": fee_app, "tests/test_logic.py": fee_test}, _full_cfg())
    r = run_cli(review_root, "check", "--since", "", "--jobs", "1")
    assert r.returncode == 2
    m = parse_json(r)
    assert m["verdict"] == "REVIEW" and m["stubs"]

    r = run_cli(review_root, "check", "--since", "", "--jobs", "1", "--format", "json")
    m = parse_json(r)
    bundle = review_root / ".doneproof" / "runs" / m["run_id"] / "bundle.zip"
    r = run_cli(review_root, "verify", str(bundle))
    verified = parse_json(r)
    assert r.returncode == 2 and verified["status"] == "VERIFIED"
    assert verified["verdict"] == "REVIEW" and verified["completion_verified"] is False
    bad = review_root / "bad.zip"
    data = bytearray(bundle.read_bytes())
    data[len(data) // 2] ^= 1
    bad.write_bytes(bytes(data))
    r = run_cli(review_root, "verify", str(bad))
    assert r.returncode == 1 and parse_json(r)["status"] == "TAMPERED_BUNDLE"


def test_cli_claim_audit_and_missing_file(tmp_path: Path):
    files = {
        "logic.py": "def f(x):\n    if x > 0:\n        return 1\n    return 0\n",
        "tests/test_logic.py": "from logic import f\n\ndef test_f():\n    assert f(1) == 1\n",
    }
    root = write_project(tmp_path / "p", files, _full_cfg())
    msg = root / "agent.txt"
    msg.write_text("All tests pass and 100% coverage.", encoding="utf-8")
    r = run_cli(root, "check", "--quick", "--since", "", "--agent-message", str(msg))
    assert r.returncode == 1
    m = parse_json(r)
    assert any("UNSUPPORTED_CLAIM" in x for x in m["reasons"])
    assert m["coverage"]["percent"] < 100.0
    msg.write_text("All tests pass.", encoding="utf-8")
    r = run_cli(root, "check", "--quick", "--since", "", "--agent-message", str(msg))
    assert r.returncode == 0 and parse_json(r)["verdict"] == "PASS"


def test_cli_report_no_runs_is_config_error(tmp_path: Path):
    root = write_project(tmp_path, {"logic.py": "x = 1\n", "tests/test_x.py": "def test_x():\n    assert True\n"}, _full_cfg())
    r = run_cli(root, "report")
    assert r.returncode == 3 and "no runs" in r.stderr
