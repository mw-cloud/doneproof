from __future__ import annotations

from pathlib import Path

import pytest

from conftest import default_config, write_project
from doneproof.config import load_config
from doneproof.errors import ConfigError
from doneproof.mutation.runner import run_mutation


APP = "def add(a, b):\n    return a + b\n"
GOOD_TEST = "from logic import add\n\ndef test_add():\n    assert add(2, 3) == 5\n    assert add(-1, 1) == 0\n"
WEAK_TEST = "from logic import add\n\ndef test_add():\n    assert add(2, 3) is not None\n"


def _project(tmp_path: Path, test: str = GOOD_TEST, **cfg_overrides) -> tuple[Path, dict]:
    cfg = default_config(mutation={"operators": ["AOR", "RVR"], "jobs": 1, **cfg_overrides.get("mutation", {})})
    root = write_project(tmp_path / "p", {"logic.py": APP, "tests/test_logic.py": test}, cfg)
    return root, load_config(root)


def test_all_mutants_killed(tmp_path: Path):
    root, cfg = _project(tmp_path)
    report = run_mutation(root, cfg, None)
    assert report["skipped"] is False
    assert report["total"] == 2 and report["killed"] == 2 and report["survived"] == 0
    assert report["mkr"] == 1.0 and report["invalid"] == 0 and report["survivors"] == []
    assert report["files"] == ["logic.py"] and report["cache_hits"] == 0
    for op in ("AOR", "RVR"):
        assert op in report["operators"]


def test_survivor_is_reported_with_diff(tmp_path: Path):
    root, cfg = _project(tmp_path, WEAK_TEST)
    report = run_mutation(root, cfg, None)
    assert report["survived"] == 1 and report["killed"] == 1
    assert report["mkr"] == 0.5
    survivor = report["survivors"][0]
    assert survivor["file"] == "logic.py" and survivor["line"] == 2 and survivor["op"] == "AOR"
    assert "return a - b" in survivor["diff"]


def test_equivalent_whitelist_excludes_from_denominator(tmp_path: Path):
    wl = [{"file": "logic.py", "line": 2, "op": "RVR", "reason": "documented equivalent"}]
    root, cfg = _project(tmp_path, mutation={"equivalent_whitelist": wl})
    report = run_mutation(root, cfg, None)
    assert report["total"] == 2 and report["killed"] == 1 and report["survived"] == 0
    assert report["equivalent"] == 1 and report["mkr"] == 1.0
    assert report["equivalent_mutants"][0]["reason"] == "documented equivalent"


def test_max_mutants_limit(tmp_path: Path):
    root, cfg = _project(tmp_path)
    report = run_mutation(root, cfg, None, max_mutants=1)
    assert report["total"] == 1 and report["killed"] == 1
    with pytest.raises(ConfigError):
        run_mutation(root, cfg, None, max_mutants=0)
    with pytest.raises(ConfigError):
        run_mutation(root, cfg, None, jobs=0)


def test_changed_lines_restrict_scope(tmp_path: Path):
    root, cfg = _project(tmp_path)
    report = run_mutation(root, cfg, {"logic.py": {2}})
    assert report["total"] == 2
    report = run_mutation(root, cfg, {"logic.py": {1}})
    assert report["total"] == 0 and report["mkr"] == 1.0
    report = run_mutation(root, cfg, {})
    assert report["total"] == 0


def test_cache_hit_and_invalidation(tmp_path: Path):
    root, cfg = _project(tmp_path)
    first = run_mutation(root, cfg, None)
    assert first["cache_hits"] == 0 and first["killed"] == 2
    second = run_mutation(root, cfg, None)
    assert second["cache_hits"] == 2 and second["killed"] == 2
    (root / "tests/test_logic.py").write_text(GOOD_TEST + "\ndef test_extra():\n    assert True\n", encoding="utf-8")
    third = run_mutation(root, cfg, None)
    assert third["cache_hits"] == 0 and third["killed"] == 2


def test_timeout_counts_as_kill(tmp_path: Path):
    # Original: spin(-1) sets x=0, then 0 < 0 is false and it returns 0.
    # ROR mutant `while x <= 0: x = 0` keeps x at 0 forever -> only a timeout can stop it.
    app = "def spin(x):\n    while x < 0:\n        x = 0\n    return x\n"
    test = "from logic import spin\n\ndef test_spin():\n    assert spin(-1) == 0\n"
    cfg = default_config(mutation={"operators": ["ROR"], "timeout_ms": 1500, "jobs": 1})
    root = write_project(tmp_path / "p", {"logic.py": app, "tests/test_logic.py": test}, cfg)
    report = run_mutation(root, load_config(root), None)
    assert report["total"] == 1 and report["killed"] == 1 and report["mkr"] == 1.0
    assert report["timeout_kills"] == 1
    from doneproof.mutation.operators import generate_mutants
    mutants, _ = generate_mutants("logic.py", app, ["ROR"])
    assert "while x <= 0:\n        x = 0\n" in mutants[0].source


def test_exclude_files_and_exclude_dirs(tmp_path: Path):
    root, cfg = _project(tmp_path)
    (root / "logic.py").write_text(APP, encoding="utf-8")
    report = run_mutation(root, cfg, None, exclude_files={"logic.py"})
    assert report["total"] == 0 and report["files"] == []
