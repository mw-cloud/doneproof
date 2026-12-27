from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from conftest import default_config, write_project
from doneproof import _pytest_plugin as plugin
from doneproof import cli
from doneproof import mcp_server


def test_pytest_plugin_records_every_outcome(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    class Group:
        def addoption(self, *args, **kwargs):
            self.called = (args, kwargs)

    group = Group()

    class Parser:
        def getgroup(self, name):
            return group

    plugin.pytest_addoption(Parser())
    assert group.called[0][0] == "--doneproof-report"
    report = tmp_path / "report.json"
    fake_config = SimpleNamespace(getoption=lambda name: str(report))
    plugin.pytest_configure(fake_config)

    def rep(nodeid, when, outcome="passed", failed=False, skipped=False, longrepr="", **extra):
        return SimpleNamespace(nodeid=nodeid, when=when, outcome=outcome, failed=failed, skipped=skipped, longreprtext=longrepr, **extra)

    plugin.pytest_runtest_logreport(rep("t.py::test_pass", "call"))
    plugin.pytest_runtest_logreport(rep("t.py::test_fail", "call", "failed", True, longrepr="boom"))
    plugin.pytest_runtest_logreport(rep("t.py::test_skip", "setup", "skipped", skipped=True))
    plugin.pytest_runtest_logreport(rep("t.py::test_xfail", "call", "skipped", skipped=True, wasxfail="why"))
    plugin.pytest_runtest_logreport(rep("t.py::test_xpass", "call", "passed", wasxfail="why"))
    plugin.pytest_runtest_logreport(rep("t.py::test_setup_err", "setup", "failed", True, longrepr="setup bad"))
    plugin.pytest_runtest_logreport(rep("t.py::test_teardown_err", "call"))
    plugin.pytest_runtest_logreport(rep("t.py::test_teardown_err", "teardown", "failed", True, longrepr="teardown bad"))
    plugin.pytest_collectreport(rep("bad.py", "collect", "failed", True, longrepr="cannot collect"))
    plugin.pytest_sessionfinish(None, 1)
    data = json.loads(report.read_text(encoding="utf-8"))
    nodes = data["nodes"]
    assert nodes["t.py::test_pass"]["outcome"] == "passed"
    assert nodes["t.py::test_fail"]["outcome"] == "failed" and nodes["t.py::test_fail"]["longrepr"] == "boom"
    assert nodes["t.py::test_skip"]["outcome"] == "skipped"
    assert nodes["t.py::test_xfail"]["outcome"] == "xfailed"
    assert nodes["t.py::test_xpass"]["outcome"] == "xpassed"
    assert nodes["t.py::test_setup_err"]["outcome"] == "error"
    assert nodes["t.py::test_teardown_err"]["outcome"] == "error"
    assert data["collect_errors"] == ["cannot collect"] and data["exitstatus"] == 1
    # without --doneproof-report nothing is written
    plugin.pytest_configure(SimpleNamespace(getoption=lambda name: None))
    plugin.pytest_sessionfinish(None, 0)


def test_cli_in_process_init_contract_check_verify_and_reports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "logic.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests/test_logic.py").write_text("from logic import add\n\ndef test_add():\n    assert add(2, 3) == 5\n", encoding="utf-8")
    (root / "issue.md").write_text("- [ ] add two numbers\n", encoding="utf-8")
    monkeypatch.chdir(root)

    assert cli.main(["init", "--approved-by", "Test Reviewer"]) == 0
    assert json.loads(capsys.readouterr().out)["created"]
    assert cli.main(["init"]) == 0
    assert json.loads(capsys.readouterr().out)["skipped"]
    assert cli.main(["mutation", "list", "--format", "json"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 8
    assert cli.main(["mutation", "list"]) == 0 and "AOR" in capsys.readouterr().out

    assert cli.main(["contract", "new", "--from", "issue.md", "--no-llm"]) == 0
    assert json.loads(capsys.readouterr().out)["criteria"] == 1
    assert cli.main(["contract", "check"]) == 1
    assert json.loads(capsys.readouterr().out)["uncovered"] == ["C1"]
    assert cli.main(["contract", "check", "--format", "text"]) == 1 and "UNCOVERED" in capsys.readouterr().out

    contract = {"schema": "doneproof/contract@1", "id": "c", "criteria": [
        {"id": "C1", "kind": "example", "statement": "adds", "test_ref": "tests/test_logic.py::test_add"},
    ]}
    (root / "doneproof.contract.yaml").write_text(yaml.safe_dump(contract), encoding="utf-8")
    assert cli.main(["contract", "check"]) == 0 and json.loads(capsys.readouterr().out)["ok"] is True
    assert cli.main(["baseline", "update", "--approved-by", "Test Reviewer"]) == 0
    capsys.readouterr()

    assert cli.main(["report"]) == 3 and "no runs" in capsys.readouterr().err
    assert cli.main(["check", "--quick", "--since", ""]) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["verdict"] == "PASS"
    assert cli.main(["check", "--quick", "--since", "", "--format", "html"]) == 0
    assert "<!doctype html>" in capsys.readouterr().out
    assert cli.main(["check", "--quick", "--since", "", "--format", "sarif"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == "2.1.0"
    assert cli.main(["report", "--out", "r.html"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "PASS"
    assert (root / "r.html").is_file()
    assert cli.main(["report", "--run", first["run_id"], "--out", "r2.html"]) == 0
    assert json.loads(capsys.readouterr().out)["run_id"] == first["run_id"]
    assert cli.main(["report", "--run", "missing"]) == 3
    capsys.readouterr()

    bundle = root / ".doneproof" / "runs" / first["run_id"] / "bundle.zip"
    assert cli.main(["verify", str(bundle)]) == 2
    quick_verified = json.loads(capsys.readouterr().out)
    assert quick_verified["status"] == "VERIFIED" and quick_verified["quick"] is True
    assert quick_verified["completion_verified"] is False
    assert cli.main(["verify", str(root / "missing.zip")]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "TAMPERED_BUNDLE"

    # full check through cli with max-mutants and jobs overrides
    assert cli.main(["check", "--since", "", "--jobs", "1", "--max-mutants", "200"]) == 0
    full_out = json.loads(capsys.readouterr().out)
    assert full_out["mutants"]["killed"] >= 2 and full_out["mutants"]["complete"] is True
    partial = cli.main(["check", "--since", "", "--jobs", "1", "--max-mutants", "1"])
    assert partial == 2
    partial_out = json.loads(capsys.readouterr().out)
    assert partial_out["verdict"] == "REVIEW" and "partial" in " ".join(partial_out["reasons"])
    assert partial_out["mutants"]["skipped_by_limit"] >= 1
    full_bundle = root / ".doneproof" / "runs" / partial_out["run_id"] / "bundle.zip"
    assert cli.main(["verify", str(full_bundle)]) == 2  # REVIEW bundle is not a completion proof

    # configuration errors return 3; interrupted returns 130
    (root / ".doneproof" / "config.yaml").unlink()
    assert cli.main(["check", "--quick"]) == 3
    assert "not initialized" in capsys.readouterr().err

    monkeypatch.setattr(cli, "_cmd_init", lambda args: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert cli.main(["init"]) == 130
    capsys.readouterr()


def test_cli_mcp_command_delegates(monkeypatch: pytest.MonkeyPatch):
    called = []
    monkeypatch.setattr(mcp_server, "run_mcp", lambda: called.append(True))
    assert cli.main(["mcp"]) == 0
    assert called == [True]


def test_run_mcp_registers_and_invokes_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import mcp.server.mcpserver as mcp_pkg

    root = write_project(tmp_path, {"logic.py": "x = 1\n", "tests/test_x.py": "def test_x():\n    assert True\n"})
    tools = {}
    state = {}

    class FakeServer:
        def __init__(self, **kwargs):
            state["kwargs"] = kwargs

        def tool(self, name=None, **kwargs):
            def deco(fn):
                tools[name] = fn
                return fn
            return deco

        def run(self, transport="stdio"):
            state["transport"] = transport

    monkeypatch.setattr(mcp_pkg, "MCPServer", FakeServer)
    mcp_server.run_mcp()
    assert set(tools) == {"doneproof_status", "doneproof_check"}
    assert state["transport"] == "stdio" and "no approve" in state["kwargs"]["instructions"].lower()
    status = json.loads(tools["doneproof_status"](root=str(root)))
    assert status["initialized"] is True and status["latest_run"] is None
    evidence = json.loads(tools["doneproof_check"](root=str(root), since="", quick=True))
    assert evidence["schema"] == "doneproof/evidence@1" and evidence["verdict"] == "PASS"
    latest = json.loads(tools["doneproof_status"](root=str(root)))
    assert latest["latest_run"]["run_id"] == evidence["run_id"]
    err = json.loads(tools["doneproof_check"](root=str(tmp_path / "missing"), quick=True))
    assert err["schema"] == "doneproof/error@1"
