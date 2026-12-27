from __future__ import annotations

from pathlib import Path

from doneproof.engine import run_check
from tests.conftest import default_config, write_project


def _cfg(**mutation):
    base = {"operators": ["AOR"], "jobs": 1, "max_mutants": 20, "timeout_ms": 5000}
    base.update(mutation)
    return default_config(mutation=base)


def test_utf8_bom_production_file_is_mutated(tmp_path: Path) -> None:
    project = write_project(
        tmp_path / "proj",
        {
            "logic.py": "placeholder\n",
            "tests/test_logic.py": "from logic import add\n\n\ndef test_add_hollow():\n    assert add(2, 3) is not None\n",
        },
        _cfg(),
    )
    (project / "logic.py").write_bytes(b"\xef\xbb\xbfdef add(a, b):\n    return a + b\n")
    result = run_check(project, since="", quick=False)
    mutants = result["mutants"]
    assert mutants["parse_errors"] == []
    assert mutants["total"] == 1 and mutants["files"] == ["logic.py"]
    assert mutants["survived"] == 1 and result["verdict"] == "FAIL"


def test_unparseable_production_file_is_reported_not_silently_skipped(tmp_path: Path) -> None:
    project = write_project(
        tmp_path / "proj",
        {
            "logic.py": "def double(x):\n    return x + x\n",
            "broken.py": "def broken(:\n    pass\n",
            "tests/test_logic.py": "from logic import double\n\n\ndef test_double():\n    assert double(3) == 6\n",
        },
        _cfg(),
    )
    result = run_check(project, since="", quick=False)
    mutants = result["mutants"]
    assert mutants["killed"] == 1 and mutants["survived"] == 0
    assert [e["file"] for e in mutants["parse_errors"]] == ["broken.py"]
    assert result["verdict"] == "REVIEW"
    assert any("could not parse 1 production file(s): broken.py" in r for r in result["reasons"])
    assert not any("no mutable statements" in r for r in result["reasons"])


def test_skipped_by_limit_reports_truncated_candidates(tmp_path: Path) -> None:
    project = write_project(
        tmp_path / "proj",
        {
            "logic_a.py": "def add(a, b):\n    return a + b\n",
            "logic_b.py": "def mul(a, b):\n    return a * b\n",
            "tests/test_a.py": "from logic_a import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
            "tests/test_b.py": "from logic_b import mul\n\n\ndef test_mul():\n    assert mul(2, 3) == 6\n",
        },
        _cfg(max_mutants=1),
    )
    result = run_check(project, since="", quick=False)
    mutants = result["mutants"]
    assert mutants["candidates"] == 2
    assert mutants["total"] == 1
    assert mutants["skipped_by_limit"] == 1
