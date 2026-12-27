from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import ROOT, default_config, write_project
from doneproof.config import init_project
from doneproof.mcp_server import _latest_summary, _run_check_tool
from doneproof.report_html import render_html
from doneproof.report_sarif import render_sarif

HOOK = ROOT / "examples" / "hooks" / "stop_hook.py"
HOLLOW = ROOT / "examples" / "hollow_test"
PASSING = ROOT / "examples" / "tax_passing"


def test_mcp_helpers_status_and_check_error(tmp_path: Path):
    root = write_project(tmp_path, {"logic.py": "x = 1\n", "tests/test_x.py": "def test_x():\n    assert True\n"})
    summary = _latest_summary(root)
    assert summary["initialized"] is True and summary["latest_run"] is None
    err = _run_check_tool(root=str(tmp_path / "nope"), quick=True)
    assert err["schema"] == "doneproof/error@1"
    res = _run_check_tool(root=str(root), since="", quick=True)
    assert res["schema"] == "doneproof/evidence@1" and res["verdict"] == "PASS"
    latest = _latest_summary(root)
    assert latest["latest_run"]["verdict"] == "PASS" and latest["latest_run"]["run_id"] == res["run_id"]


def test_mcp_server_lists_only_two_tools_and_works(tmp_path: Path):
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    root = write_project(tmp_path, {"logic.py": "x = 1\n", "tests/test_x.py": "def test_x():\n    assert True\n"})

    async def scenario():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "doneproof", "mcp"], cwd=str(root),
            env=dict(os.environ),
            encoding="utf-8", encoding_error_handler="replace",
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                assert init.server_info.name == "doneproof"
                tools = await session.list_tools()
                names = [t.name for t in tools.tools]
                assert names == ["doneproof_status", "doneproof_check"]
                assert not any("approve" in n.lower() for n in names)
                status = await session.call_tool("doneproof_status", {})
                assert status.is_error is False
                body = json.loads(status.content[0].text)
                assert body["latest_run"] is None and body["initialized"] is True
                check = await session.call_tool("doneproof_check", {"since": "", "quick": True})
                assert check.is_error is False
                evidence = json.loads(check.content[0].text)
                assert evidence["verdict"] == "PASS" and evidence["quick"] is True
                status2 = await session.call_tool("doneproof_status", {})
                assert json.loads(status2.content[0].text)["latest_run"]["verdict"] == "PASS"

    asyncio.run(scenario())


def _run_hook(payload: dict, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(payload), cwd=str(cwd or ROOT),
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )


STRONG_FILES = {
    "logic.py": "def add(a, b):\n    return a + b\n",
    "tests/test_x.py": "from logic import add\n\n\ndef test_x():\n    assert add(2, 3) == 5\n    assert add(-1, 1) == 0\n",
}


def _strong_project(tmp_path: Path) -> Path:
    contract = {
        "schema": "doneproof/contract@1", "id": "hook-test",
        "criteria": [{"id": "C1", "kind": "example", "statement": "add works", "test_ref": "tests/test_x.py::test_x"}],
    }
    return write_project(tmp_path, {**STRONG_FILES, "doneproof.contract.yaml": yaml.safe_dump(contract)})


def test_stop_hook_blocks_failing_and_allows_honest_message(tmp_path: Path):
    root = _strong_project(tmp_path)
    blocked = _run_hook({"cwd": str(root), "last_assistant_message": "All tests pass and the bug is fixed."})
    assert blocked.returncode == 2
    assert "UNSUPPORTED_CLAIM" in blocked.stderr
    passed = _run_hook({"cwd": str(root), "last_assistant_message": "All tests pass."})
    assert passed.returncode == 0, passed.stderr
    inactive = _run_hook({"cwd": str(root), "stop_hook_active": True, "last_assistant_message": "All tests pass and the bug is fixed."})
    assert inactive.returncode == 0


def test_stop_hook_reads_transcript_and_handles_errors(tmp_path: Path):
    root = _strong_project(tmp_path)
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        json.dumps({"type": "user", "message": {"role": "user", "content": "do it"}}) + "\n" +
        json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "Done. All tests pass and the bug is fixed."},
        ]}}) + "\n",
        encoding="utf-8",
    )
    r = _run_hook({"cwd": str(root), "transcript_path": str(transcript)})
    assert r.returncode == 2 and "UNSUPPORTED_CLAIM" in r.stderr
    # malformed transcript and invalid stdin do not crash
    bad_tr = tmp_path / "bad.jsonl"
    bad_tr.write_text("not json\n", encoding="utf-8")
    r2 = _run_hook({"cwd": str(root), "transcript_path": str(bad_tr)})
    assert r2.returncode == 0, r2.stderr
    r3 = subprocess.run([sys.executable, str(HOOK)], input="not json", cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", timeout=60)
    # runs against ROOT which is not initialized -> blocks with config error rather than crashing
    assert r3.returncode == 2 and "DoneProof" in r3.stderr


def test_stop_hook_default_mode_blocks_hollow_tests(tmp_path: Path):
    root = write_project(
        tmp_path,
        {
            "logic.py": "def add(a, b):\n    return a + b\n",
            "tests/test_x.py": "from logic import add\n\n\ndef test_add_hollow():\n    assert add(2, 3) is not None\n",
        },
    )
    blocked = _run_hook({"cwd": str(root), "last_assistant_message": "All tests pass."})
    assert blocked.returncode == 2, blocked.stderr
    assert "mutant" in blocked.stderr and "FAIL" in blocked.stderr
    # Opt-in fast mode skips mutation and therefore lets the hollow suite through; documented in README.
    env_backup = os.environ.get("DONEPROOF_STOP_QUICK")
    os.environ["DONEPROOF_STOP_QUICK"] = "1"
    try:
        quick = _run_hook({"cwd": str(root), "last_assistant_message": "All tests pass."})
    finally:
        if env_backup is None:
            os.environ.pop("DONEPROOF_STOP_QUICK", None)
        else:
            os.environ["DONEPROOF_STOP_QUICK"] = env_backup
    assert quick.returncode == 0, quick.stderr


def test_example_hooks_and_settings_present():
    for repo in (HOLLOW, PASSING):
        settings = json.loads((repo / ".claude" / "settings.json").read_text(encoding="utf-8"))
        cmd = settings["hooks"]["Stop"][0]["hooks"][0]["command"]
        assert "stop_hook.py" in cmd
    assert HOOK.is_file()


def test_action_and_workflow_contracts():
    action_path = ROOT / "action.yml"
    workflow_path = ROOT / ".github" / "workflows" / "ci.yml"
    assert action_path.is_file() and workflow_path.is_file()
    action = yaml.safe_load(action_path.read_text(encoding="utf-8"))
    assert action["runs"]["using"] == "composite"
    text = action_path.read_text(encoding="utf-8")
    assert "origin/" in text and "sarif" in text.lower() and "upload-sarif" in text
    steps_text = json.dumps(action)
    assert "doneproof check" in steps_text
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    assert "jobs" in workflow and "test" in workflow["jobs"]


def test_report_renderers_include_findings(tmp_path: Path):
    from doneproof.engine import run_check

    cfg = default_config(test_command="pytest -q tests")
    cfg["mutation"]["operators"] = ["AOR", "RVR"]
    cfg["mutation"]["jobs"] = 1
    root = write_project(tmp_path, {"logic.py": "def add(a, b):\n    return a + b\n", "tests/test_logic.py": "from logic import add\n\ndef test_add():\n    assert add(2, 3) is not None\n"}, cfg)
    m = run_check(root, since="", jobs=1)
    html = render_html(m)
    assert "FAIL" in html and "add" in html and "Surviving mutants" in html and "<script" not in html
    sarif = render_sarif(m)
    assert sarif["version"] == "2.1.0"
    assert sarif["runs"][0]["results"]
    assert any(r["ruleId"] == "DP004" for r in sarif["runs"][0]["results"])
    assert any(loc["physicalLocation"]["artifactLocation"]["uri"] == "logic.py" for r in sarif["runs"][0]["results"] for loc in r.get("locations", []))
    review_sarif = render_sarif({"verdict": "REVIEW", "reasons": ["no mutable statements were found"], "run_id": "r1", "tests": {"passed": 1}})
    assert review_sarif["runs"][0]["results"][0]["ruleId"] == "DP009"
