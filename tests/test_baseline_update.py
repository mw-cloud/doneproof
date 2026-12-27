from __future__ import annotations

import os
from pathlib import Path

from doneproof.config import load_config
from doneproof.engine import run_check
from tests.conftest import default_config, parse_json, run_cli, write_project

APP = "def add(a, b):\n    return a + b\n"
TEST_V1 = "from logic import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
TEST_V2 = "from logic import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n    assert add(0, 0) == 0\n"


def test_baseline_update_trusts_tests_without_touching_config_or_key(tmp_path: Path, monkeypatch) -> None:
    project = write_project(tmp_path / "proj", {"logic.py": APP, "tests/test_logic.py": TEST_V1}, default_config(sign={"enabled": True}))
    cfg_before = (project / ".doneproof" / "config.yaml").read_text(encoding="utf-8")
    key_before = (project / ".doneproof" / "key.ed25519").read_bytes()

    (project / "tests" / "test_logic.py").write_text(TEST_V2, encoding="utf-8", newline="\n")
    tampered = run_check(project, since="", quick=True)
    assert tampered["verdict"] == "FAIL"
    assert any("TAMPER" in r for r in tampered["reasons"])

    refused = run_cli(project, "baseline", "update")
    assert refused.returncode == 3 and ("human confirmation" in refused.stderr or "cancelled" in refused.stderr)
    with monkeypatch.context() as mp:
        mp.setenv("CLAUDECODE", "1")
        agent_refused = run_cli(project, "baseline", "update", "--approved-by", "Agent")
        agent_refused_interactive = run_cli(project, "baseline", "update")
    assert agent_refused.returncode == 3 and "agent environment" in agent_refused.stderr
    assert agent_refused_interactive.returncode == 3 and "agent environment" in agent_refused_interactive.stderr
    reviewed = run_check(project, since="", quick=True)
    assert reviewed["verdict"] == "FAIL"  # refused update changed nothing

    proc = run_cli(project, "baseline", "update", "--approved-by", "Test Reviewer")
    assert proc.returncode == 0, proc.stderr
    out = parse_json(proc)
    assert out["updated"] is True and out["files"] >= 1
    assert out["approved_by"] == "Test Reviewer" and out["config_pinned"] is True

    after = run_check(project, since="", quick=True)
    assert after["verdict"] == "PASS", after["reasons"]
    assert (project / ".doneproof" / "config.yaml").read_text(encoding="utf-8") == cfg_before
    assert (project / ".doneproof" / "key.ed25519").read_bytes() == key_before
    assert load_config(project)["since"] == ""


def test_baseline_update_requires_initialized_project(tmp_path: Path) -> None:
    proc = run_cli(tmp_path, "baseline", "update")
    assert proc.returncode == 3
