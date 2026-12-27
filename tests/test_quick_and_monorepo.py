from __future__ import annotations

import json
from pathlib import Path

from doneproof.engine import run_check
from doneproof.runner import build_test_argv, pytest_config_decision
from tests.conftest import default_config, write_project


def test_quick_runs_stub_hunter_and_reports_unknowns(tmp_path: Path) -> None:
    project = write_project(
        tmp_path / "proj",
        {
            "fees.py": (
                "def fee(kind):\n"
                "    if kind == 'vip':\n"
                "        return 42\n"
                "    if kind == 'basic':\n"
                "        return 42\n"
                "    return 42\n"
            ),
            "tests/test_fees.py": (
                "from fees import fee\n\n\n"
                "def test_fee():\n"
                "    assert fee('vip') == 42\n"
                "    assert fee('basic') == 42\n"
                "    assert fee('other') == 42\n"
            ),
        },
        default_config(),
    )
    result = run_check(project, since="", quick=True)
    assert result["tests"]["passed"] == 1
    assert len(result["stubs"]) >= 1
    assert result["verdict"] == "REVIEW"
    assert result["checks"]["stubs"]["status"] == "REVIEW"
    assert result["checks"]["mutation"]["status"] == "UNKNOWN"
    assert result["checks"]["oracle"]["status"] == "UNKNOWN"
    unknown_names = {u["check"] for u in result["unknowns"]}
    assert {"mutation", "oracle"} <= unknown_names
    assert all(u["reason"] for u in result["unknowns"])


def test_full_manifest_marks_unconfigured_oracle_unknown(tmp_path: Path) -> None:
    project = write_project(
        tmp_path / "proj",
        {
            "logic.py": "def double(x):\n    return x * 2\n",
            "tests/test_logic.py": "from logic import double\n\n\ndef test_double():\n    assert double(4) == 8\n    assert double(0) == 0\n",
        },
        default_config(),
    )
    result = run_check(project, since="", quick=False)
    assert result["verdict"] == "PASS", result["reasons"]
    assert result["checks"]["mutation"]["status"] == "PASS"
    assert result["checks"]["tests"]["status"] == "PASS"
    assert result["checks"]["oracle"]["status"] == "UNKNOWN"
    assert [u["check"] for u in result["unknowns"]] == ["oracle"]
    assert "oracle.mode is none" in result["unknowns"][0]["reason"]
    # The extra checks are part of the signed manifest.
    from doneproof.signing import verify_signature

    assert verify_signature(result) == (False, "unsigned")
    assert (project / ".doneproof" / "runs" / result["run_id"] / "manifest.json").is_file()
    stored = json.loads((project / ".doneproof" / "runs" / result["run_id"] / "manifest.json").read_text(encoding="utf-8"))
    assert stored["checks"] == result["checks"] and stored["unknowns"] == result["unknowns"]


def test_monorepo_child_inherits_ancestor_pytest_config(tmp_path: Path) -> None:
    mono = tmp_path / "mono"
    (mono / ".git").mkdir(parents=True)
    (mono / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = "-k test_a"\n', encoding="utf-8", newline="\n",
    )
    child = write_project(
        mono / "packages" / "pkg",
        {
            "logic.py": "def double(x):\n    return x * 2\n",
            "tests/test_logic.py": (
                "from logic import double\n\n\n"
                "def test_a():\n"
                "    assert double(4) == 8\n"
                "    assert double(0) == 0\n\n\n"
                "def test_b():\n"
                "    assert double(3) == 999  # intentionally failing, would run without ancestor -k\n"
            ),
        },
        default_config(),
    )
    assert pytest_config_decision(child)["mode"] == "inherited-ancestor"
    argv = build_test_argv("pytest -q tests", tmp_path / "r.json", root=child)
    assert "-c" not in argv
    result = run_check(child, since="", quick=False)
    assert result["commands"][0]["pytest_config"]["mode"] == "inherited-ancestor"
    assert result["tests"]["passed"] == 1 and result["tests"]["failed"] == 0
    assert result["verdict"] == "PASS", result["reasons"]
