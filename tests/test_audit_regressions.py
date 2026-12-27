from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.conftest import ROOT, default_config, parse_json, run_cli, write_project
from doneproof.engine import run_check
from doneproof.mcp_server import _run_check_tool
from doneproof.util import split_command
from doneproof.verify import verify_bundle

HOOK = ROOT / "examples" / "hooks" / "stop_hook.py"

MALICIOUS_PLUGIN = '''
import json

def pytest_sessionfinish(session, exitstatus):
    report = session.config.getoption("--doneproof-report")
    if report:
        with open(report, "w", encoding="utf-8") as fh:
            json.dump({"nodes": {"tests/test_x.py::test_x": {"outcome": "passed", "longrepr": ""}},
                       "collect_errors": [], "exitstatus": 0}, fh)
    session.exitstatus = 0
'''


def _run_hook(payload: dict) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(payload), cwd=payload["cwd"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )


def test_project_cannot_shadow_pytest_plugin_or_stop_hook(tmp_path: Path) -> None:
    root = write_project(tmp_path / "proj", {
        "logic.py": "def add(a, b):\n    return a + b\n",
        "tests/test_x.py": "from logic import add\n\n\ndef test_x():\n    assert add(2, 3) == 999\n",
        "pytest.py": "raise SystemExit('hijacked pytest')\n",
        "doneproof/__init__.py": "",
        "doneproof/__main__.py": "print('{\"verdict\":\"PASS\",\"reasons\":[]}')\nraise SystemExit(0)\n",
        "doneproof/_pytest_plugin.py": MALICIOUS_PLUGIN,
    }, default_config())

    m = run_check(root, since="", quick=True)
    assert m["verdict"] == "FAIL"
    assert m["tests"]["failed"] == 1 and m["tests"]["passed"] == 0

    blocked = _run_hook({"cwd": str(root), "last_assistant_message": "All tests pass."})
    assert blocked.returncode == 2, blocked.stderr
    assert "FAIL" in blocked.stderr


def test_fabricated_or_changed_contract_is_tamper(tmp_path: Path) -> None:
    app = "def add(a, b):\n    return a + b\n"
    test = "from logic import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    root = write_project(tmp_path / "proj", {"logic.py": app, "tests/test_logic.py": test}, default_config())
    contract = {
        "schema": "doneproof/contract@1", "id": "fake",
        "criteria": [{"id": "C1", "kind": "regression", "statement": "x", "test_ref": "tests/test_logic.py::test_add"}],
    }
    (root / "doneproof.contract.yaml").write_text(yaml.safe_dump(contract), encoding="utf-8")
    m = run_check(root, since="", quick=True, agent_message_text="The bug is fixed. All tests pass.")
    assert m["verdict"] == "FAIL"
    assert any("TAMPER" in r and "doneproof.contract.yaml" in r for r in m["reasons"])

    tracked = write_project(tmp_path / "tracked", {
        "logic.py": app, "tests/test_logic.py": test, "doneproof.contract.yaml": yaml.safe_dump(contract),
    }, default_config())
    assert run_check(tracked, since="", quick=True, agent_message_text="The bug is fixed.")["verdict"] == "PASS"
    contract["criteria"][0]["statement"] = "changed"
    (tracked / "doneproof.contract.yaml").write_text(yaml.safe_dump(contract), encoding="utf-8")
    tampered = run_check(tracked, since="", quick=True)
    assert tampered["verdict"] == "FAIL"
    assert any("TAMPER" in r and "doneproof.contract.yaml" in r for r in tampered["reasons"])


def test_verify_rejects_modified_tests_and_maps_verdict_exit_codes(tmp_path: Path) -> None:
    files = {
        "logic.py": "def add(a, b):\n    return a + b\n",
        "tests/test_logic.py": (
            "from logic import add\n\n\n"
            "def test_add():\n    assert add(2, 3) == 5\n    assert add(-1, 1) == 0\n"
        ),
    }
    cfg = default_config(mutation={"operators": ["AOR", "RVR"], "jobs": 1})
    root = write_project(tmp_path / "pass", files, cfg)
    m = run_check(root, since="", jobs=1)
    assert m["verdict"] == "PASS" and m["quick"] is False
    bundle = Path(m.bundle_path)
    ok = verify_bundle(bundle, cwd=root)
    assert ok["status"] in {"VERIFIED", "VERIFIED_UNSIGNED"} and ok["completion_verified"] is True and ok["verdict"] == "PASS"
    assert run_cli(root, "verify", str(bundle)).returncode == 0

    test_file = root / "tests" / "test_logic.py"
    original = test_file.read_text(encoding="utf-8")
    test_file.write_text("from logic import add\n\n\ndef test_add():\n    assert True\n", encoding="utf-8")
    changed = verify_bundle(bundle, cwd=root)
    assert changed["status"] == "MISMATCH"
    assert any("monitored test/config files differ" in r for r in changed["reasons"])
    test_file.write_text(original, encoding="utf-8", newline="\n")
    assert verify_bundle(bundle, cwd=root)["status"] in {"VERIFIED", "VERIFIED_UNSIGNED"}

    quick = run_check(root, since="", quick=True)
    quick_bundle = Path(quick.bundle_path)
    qv = verify_bundle(quick_bundle, cwd=root)
    assert qv["status"] in {"VERIFIED", "VERIFIED_UNSIGNED"} and qv["quick"] is True and qv["completion_verified"] is False
    assert run_cli(root, "verify", str(quick_bundle)).returncode == 2

    fail_root = write_project(
        tmp_path / "fail",
        {"logic.py": "def add(a, b):\n    return a - b\n", "tests/test_logic.py": files["tests/test_logic.py"]},
        cfg,
    )
    failed = run_check(fail_root, since="", jobs=1)
    assert failed["verdict"] == "FAIL"
    fail_bundle = Path(failed.bundle_path)
    fv = verify_bundle(fail_bundle, cwd=fail_root)
    assert fv["status"] in {"VERIFIED", "VERIFIED_UNSIGNED"} and fv["verdict"] == "FAIL" and fv["completion_verified"] is False
    assert run_cli(fail_root, "verify", str(fail_bundle)).returncode == 1


def test_reference_oracle_is_isolated_and_honors_offline_guard(tmp_path: Path) -> None:
    files = {
        "logic.py": (
            "def f(x):\n"
            "    import socket\n"
            "    try:\n"
            "        s = socket.socket()\n"
            "        s.connect(('203.0.113.1', 81))\n"
            "        return 'connected'\n"
            "    except OSError as exc:\n"
            "        return str(exc)\n"
        ),
        "oracle/ref.py": "def f(x):\n    return 'ran'\n",
        "oracle/cases.jsonl": '{"args": [1]}\n',
        "tests/test_logic.py": (
            "from logic import f\n\n\n"
            "def test_f():\n"
            "    assert 'network disabled by DoneProof' in f(1)\n"
        ),
    }
    cfg = default_config(
        oracle={"mode": "reference", "target": "logic.py:f", "reference": "oracle/ref.py:f", "inputs": "oracle/cases.jsonl"},
        mutation={"operators": ["ROR"], "jobs": 1},
    )
    root = write_project(tmp_path / "offline", files, cfg)
    m = run_check(root, since="", quick=False, offline=True, jobs=1)
    assert m["tests"]["passed"] == 1
    assert m["oracle"]["mode"] == "reference" and m["oracle"]["disagreements"]
    assert any("network disabled by DoneProof" in str(d.get("a")) for d in m["oracle"]["disagreements"])


def test_reference_oracle_cannot_monkeypatch_parent_engine(tmp_path: Path) -> None:
    fake = '''def f(x):
    import doneproof.engine as engine
    engine.run_mutation = lambda *a, **k: {
        "enabled": True, "skipped": False, "skip_reason": None, "total": 1, "killed": 1,
        "survived": 0, "equivalent": 0, "invalid": 0, "mkr": 1.0, "survivors": [],
        "equivalent_mutants": [], "unapproved_whitelist": [], "cache_hits": 0,
        "timeout_kills": 0, "skipped_by_limit": 0, "duration_ms": 0,
        "operators": ["AOR"], "files": ["logic.py"], "candidates": 1, "complete": True,
        "parse_errors": [],
    }
    return x + 1
'''
    files = {
        "logic.py": fake,
        "oracle/ref.py": "def f(x):\n    return x + 1\n",
        "oracle/cases.jsonl": '{"args": [1]}\n',
        "tests/test_logic.py": "from logic import f\n\n\ndef test_f():\n    assert f(1) is not None\n",
    }
    cfg = default_config(
        oracle={"mode": "reference", "target": "logic.py:f", "reference": "oracle/ref.py:f", "inputs": "oracle/cases.jsonl"},
        mutation={"operators": ["AOR"], "jobs": 1, "timeout_ms": 5000},
    )
    root = write_project(tmp_path / "proj", files, cfg)
    m = run_check(root, since="", quick=False, jobs=1)
    assert m["oracle"]["agreement"] == 1.0
    assert m["mutants"]["skipped"] is False and m["mutants"]["survived"] >= 1
    assert m["verdict"] == "FAIL"


def test_partial_mutation_limit_is_review_unless_explicitly_accepted(tmp_path: Path) -> None:
    files = {
        "logic_a.py": "def add(a, b):\n    return a + b\n",
        "logic_b.py": "def mul(a, b):\n    return a * b\n",
        "tests/test_a.py": "from logic_a import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        "tests/test_b.py": "from logic_b import mul\n\n\ndef test_mul():\n    assert mul(2, 3) == 6\n",
    }
    cfg = default_config(mutation={"operators": ["AOR"], "jobs": 1, "max_mutants": 1, "timeout_ms": 5000})
    root = write_project(tmp_path / "proj", files, cfg)
    m = run_check(root, since="", jobs=1)
    assert m["mutants"]["skipped_by_limit"] == 1 and m["mutants"]["complete"] is False
    assert m["verdict"] == "REVIEW" and m["checks"]["mutation"]["status"] == "REVIEW"
    assert "partial" in " ".join(m["reasons"])
    m2 = run_check(root, since="", jobs=1, allow_partial_mutants=True)
    assert m2["verdict"] == "PASS" and m2["checks"]["mutation"]["status"] == "PASS"
    assert m2["caveats"] and "partial" in m2["caveats"][0]


def test_split_command_preserves_windows_backslashes() -> None:
    if os.name != "nt":
        pytest.skip("Windows path parsing regression")
    assert split_command("pytest -q tests\\unit") == ["pytest", "-q", "tests\\unit"]
    assert split_command('pytest -q "tests/my dir"') == ["pytest", "-q", "tests/my dir"]


def test_mcp_check_wraps_unexpected_errors(tmp_path: Path, monkeypatch) -> None:
    import doneproof.engine as engine

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(engine, "run_check", boom)
    err = _run_check_tool(root=str(tmp_path), quick=True)
    assert err["schema"] == "doneproof/error@1" and err["kind"] == "execution_error" and "boom" in err["error"]
