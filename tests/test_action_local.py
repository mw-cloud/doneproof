from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.conftest import ROOT, default_config, write_project


def _tool(name: str, windows_rel: tuple[str, ...]) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    if os.name == "nt":
        roots = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("LOCALAPPDATA", "")]
        for root in roots:
            if not root:
                continue
            for rel in windows_rel:
                candidate = Path(root) / rel
                if candidate.is_file():
                    return str(candidate)
    return None


BASH = _tool("bash", ("Git/bin/bash.exe", "Git/usr/bin/bash.exe", "Programs/Git/bin/bash.exe"))
GIT = _tool("git", ("Git/cmd/git.exe", "Programs/Git/cmd/git.exe"))

pytestmark = pytest.mark.skipif(BASH is None or GIT is None, reason="needs bash and git (install Git for Windows/Linux)")

TEST = (
    "from logic import add, double\n\n\n"
    "def test_add():\n"
    "    assert add(2, 3) == 5\n"
    "    assert add(-1, 1) == 0\n\n\n"
    "def test_double():\n"
    "    assert double(4) == 8\n"
    "    assert double(0) == 0\n"
    "    assert double(-3) == -6\n"
)
BASE_APP = "def add(a, b):\n    return a + b\n\n\ndef double(x):\n    return x + x\n"
FEATURE_APP = "def add(a, b):\n    return a + b\n\n\ndef double(x):\n    return x * 2\n"


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        [GIT, *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _action_run_script() -> str:
    action = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
    steps = action["runs"]["steps"]
    check = next(s for s in steps if s.get("id") == "check")
    return check["run"]


def test_action_composite_run_script_locally(tmp_path: Path) -> None:
    project = write_project(
        tmp_path / "proj",
        {"logic.py": BASE_APP, "tests/test_logic.py": TEST},
        default_config(sign={"enabled": True}, mutation={"max_mutants": 20, "jobs": 2, "timeout_ms": 5000}),
    )
    _git(project, "init", "-b", "main")
    _git(project, "config", "user.email", "doneproof@example.invalid")
    _git(project, "config", "user.name", "DoneProof Test")
    _git(project, "config", "core.autocrlf", "false")
    _git(project, "add", "-A")
    _git(project, "commit", "-m", "base")
    base_sha = _git(project, "rev-parse", "HEAD")
    _git(project, "update-ref", "refs/remotes/origin/main", base_sha)

    (project / "logic.py").write_text(FEATURE_APP, encoding="utf-8", newline="\n")
    _git(project, "add", "logic.py")
    _git(project, "commit", "-m", "feature: double via multiplication")

    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    shim = shim_dir / "doneproof"
    shim.write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" -m doneproof "$@"\n', encoding="utf-8", newline="\n")
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    script_path = tmp_path / "action_run.sh"
    script_path.write_text(_action_run_script(), encoding="utf-8", newline="\n")

    def run_action(index: int) -> tuple[subprocess.CompletedProcess[str], dict[str, str], Path]:
        gh_out = tmp_path / f"github_output_{index}.txt"
        gh_out.write_text("", encoding="utf-8")
        sarif = project / f"doneproof_{index}.sarif"
        env = os.environ.copy()
        env.update({
            "PATH": str(shim_dir) + os.pathsep + env.get("PATH", ""),
            "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
            "GITHUB_OUTPUT": str(gh_out),
            "INPUT_SINCE": "",
            "INPUT_MAX_MUTANTS": "20",
            "INPUT_AGENT_MESSAGE": "",
            "INPUT_SARIF_FILE": sarif.name,
            "BASE_REF": "main",
            "PYTHONIOENCODING": "utf-8",
        })
        proc = subprocess.run(
            [BASH, str(script_path)], cwd=str(project), env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
        )
        outputs: dict[str, str] = {}
        for line in gh_out.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                outputs[key] = value
        return proc, outputs, sarif

    proc, outputs, sarif = run_action(1)
    assert proc.returncode == 0, proc.stderr
    assert "DoneProof diff base: origin/main" in proc.stdout
    assert outputs == {"exit_code": "0", "sarif": "doneproof_1.sarif"}
    assert "DoneProof verdict: PASS" in proc.stdout
    assert sarif.is_file() and json.loads(sarif.read_text(encoding="utf-8"))["version"] == "2.1.0"

    # Tamper with the trusted tests: the same composite script must report FAIL and emit findings.
    tests_file = project / "tests" / "test_logic.py"
    tests_file.write_text(TEST + "\n# weakened by an agent\n", encoding="utf-8", newline="\n")
    _git(project, "add", "tests/test_logic.py")
    _git(project, "commit", "-m", "tamper: edit tests")
    proc, outputs, sarif = run_action(2)
    assert proc.returncode == 0, proc.stderr
    assert outputs == {"exit_code": "1", "sarif": "doneproof_2.sarif"}
    assert "DoneProof verdict: FAIL" in proc.stdout
    data = json.loads(sarif.read_text(encoding="utf-8"))
    assert data["version"] == "2.1.0"
    results = data["runs"][0]["results"]
    assert results and any(r["ruleId"] == "DP001" for r in results), results
    assert "TAMPER" in results[0]["message"]["text"]


def test_action_falls_back_to_full_tree_when_base_ref_missing(tmp_path: Path) -> None:
    project = write_project(
        tmp_path / "proj",
        {"logic.py": BASE_APP, "tests/test_logic.py": TEST},
        default_config(sign={"enabled": True}, mutation={"max_mutants": 20, "jobs": 1, "timeout_ms": 5000}),
    )
    _git(project, "init", "-b", "main")
    _git(project, "config", "user.email", "doneproof@example.invalid")
    _git(project, "config", "user.name", "DoneProof Test")
    _git(project, "config", "core.autocrlf", "false")
    _git(project, "add", "-A")
    _git(project, "commit", "-m", "only commit")
    # no origin/main and no HEAD~1: a depth-1/shallow-checkout shape

    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    shim = shim_dir / "doneproof"
    shim.write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" -m doneproof "$@"\n', encoding="utf-8", newline="\n")
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    script_path = tmp_path / "action_run.sh"
    script_path.write_text(_action_run_script(), encoding="utf-8", newline="\n")

    def run_case(index: int, full_input: str) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
        gh_out = tmp_path / f"github_out_{index}.txt"
        gh_out.write_text("", encoding="utf-8")
        sarif = project / f"out_{index}.sarif"
        env = os.environ.copy()
        env.update({
            "PATH": str(shim_dir) + os.pathsep + env.get("PATH", ""),
            "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
            "GITHUB_OUTPUT": str(gh_out),
            "INPUT_SINCE": "",
            "INPUT_FULL": full_input,
            "INPUT_MAX_MUTANTS": "20",
            "INPUT_AGENT_MESSAGE": "",
            "INPUT_SARIF_FILE": sarif.name,
            "BASE_REF": "main",
            "PYTHONIOENCODING": "utf-8",
        })
        proc = subprocess.run(
            [BASH, str(script_path)], cwd=str(project), env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
        )
        outputs: dict[str, str] = {}
        for line in gh_out.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                outputs[key] = value
        return proc, outputs

    proc, outputs = run_case(1, "false")
    assert proc.returncode == 0, proc.stderr
    assert "no usable base ref" in proc.stdout
    assert outputs.get("exit_code") == "0", proc.stdout + proc.stderr
    assert "DoneProof verdict: PASS" in proc.stdout

    proc2, outputs2 = run_case(2, "true")
    assert proc2.returncode == 0, proc2.stderr
    assert "DoneProof diff base: <full tree>" in proc2.stdout
    assert outputs2.get("exit_code") == "0", proc2.stdout + proc2.stderr
