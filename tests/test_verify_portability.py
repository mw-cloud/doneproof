from __future__ import annotations

import shutil
from pathlib import Path

from doneproof.engine import run_check
from doneproof.runner import build_test_argv, isolate_pytest_config
from doneproof.verify import verify_bundle
from tests.conftest import default_config, write_project


def test_verify_replays_after_moving_project_out_of_ancestor_config(tmp_path: Path) -> None:
    outer = tmp_path / "outer"
    outer.mkdir()
    (outer / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = "-q"\n', encoding="utf-8", newline="\n",
    )
    project = write_project(
        outer / "nested" / "proj",
        {
            "logic.py": "def add(a, b):\n    return a + b\n",
            "tests/test_logic.py": (
                "from logic import add\n\n\n"
                "def test_add():\n"
                "    assert add(2, 3) == 5\n"
                "    assert add(-1, 1) == 0\n"
            ),
        },
        default_config(sign={"enabled": True}),
    )
    result = run_check(project, since="", quick=True)
    assert result["verdict"] == "PASS", result["reasons"]

    copied = tmp_path / "elsewhere" / "proj"
    shutil.copytree(project, copied)
    bundle_copy = copied / ".doneproof" / "runs" / result["run_id"] / "bundle.zip"
    assert bundle_copy.is_file()
    verification = verify_bundle(bundle_copy, cwd=copied, replay=True)
    assert verification["status"] == "VERIFIED", verification
    assert verification["replayed_commands"][0]["ok"] is True
    assert verify_bundle(result.bundle_path, cwd=project, replay=True)["status"] == "VERIFIED"


def test_isolate_pytest_config_rules(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    argv = isolate_pytest_config(["python", "-m", "pytest", "-q", "tests", f"--rootdir={empty}"], empty)
    assert "-c" in argv and argv[-1].endswith("pytest.ini")
    assert argv[argv.index("-c") + 1] != str(empty / "pytest.ini")

    local = tmp_path / "local"
    local.mkdir()
    (local / "pyproject.toml").write_text("[tool.pytest.ini_options]\naddopts = '-q'\n", encoding="utf-8")
    built = build_test_argv("pytest -q tests", tmp_path / "r.json", root=local)
    assert "-c" not in built
    explicit = isolate_pytest_config(["python", "-m", "pytest", "-c", "my.ini", "tests"], local)
    assert explicit == ["python", "-m", "pytest", "-c", "my.ini", "tests"]

    other = tmp_path / "other"
    other.mkdir()
    (other / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    built_other = build_test_argv("pytest tests", tmp_path / "r.json", root=other)
    assert "-c" in built_other
