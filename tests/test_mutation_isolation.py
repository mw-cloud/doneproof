from __future__ import annotations

from pathlib import Path

from doneproof.engine import run_check
from tests.conftest import default_config, write_project

FILES = {
    "logic_a.py": "def add(a, b):\n    return a + b\n",
    "logic_b.py": "def mul(a, b):\n    return a * b\n",
    "tests/test_a.py": (
        "from logic_a import add\n\n\n"
        "def test_add():\n"
        "    assert add(2, 3) == 5\n"
        "    assert add(-1, 1) == 0\n"
    ),
    "tests/test_b.py": (
        "from logic_b import mul\n\n\n"
        "def test_mul_hollow():\n"
        "    assert mul(2, 3) is not None\n"
    ),
}


def _cfg():
    return default_config(
        mutation={"operators": ["AOR"], "jobs": 1, "max_mutants": 20, "timeout_ms": 5000},
    )


def test_mutants_are_isolated_across_files(tmp_path: Path) -> None:
    project = write_project(tmp_path / "proj", FILES, _cfg())
    first = run_check(project, since="", quick=False)
    mutants = first["mutants"]
    assert mutants["total"] >= 2
    assert mutants["survived"] >= 1, mutants
    assert mutants["mkr"] < 1.0
    assert first["verdict"] == "FAIL"
    survivor_files = {s["file"] for s in mutants["survivors"]}
    assert "logic_b.py" in survivor_files

    second = run_check(project, since="", quick=False)
    assert second["mutants"]["cache_hits"] == second["mutants"]["total"] - second["mutants"].get("equivalent", 0)
    assert second["mutants"]["survived"] >= 1
    assert second["verdict"] == "FAIL"


def test_old_cache_version_is_ignored(tmp_path: Path) -> None:
    import hashlib
    import json

    from doneproof.mutation.operators import generate_mutants

    project = write_project(tmp_path / "proj", FILES, _cfg())
    # Reproduce the cache key written by the buggy (pre-isolation) runner and mark the
    # logic_b mutant as "killed"; the fixed runner must ignore it and re-execute.
    parts = ["pytest -q tests"]
    for rel in sorted(p for p in FILES if p.startswith("logic_")):
        digest = hashlib.sha256((project / rel).read_bytes()).hexdigest()
        parts.append(f"P:{rel}:{digest}")
    for rel in sorted(p for p in FILES if p.startswith("tests/")):
        digest = hashlib.sha256((project / rel).read_bytes()).hexdigest()
        parts.append(f"T:{rel}:{digest}")
    old_fp = hashlib.sha256("\n".join(sorted(parts)).encode("utf-8")).hexdigest()
    mutants, _ = generate_mutants("logic_b.py", FILES["logic_b.py"], ["AOR"])
    assert mutants
    m = mutants[0]
    old_key = hashlib.sha256(
        f"{old_fp}|{m.file}|{m.op}|{m.line}|{m.col}|{hashlib.sha256(m.source.encode('utf-8')).hexdigest()}".encode("utf-8")
    ).hexdigest()
    cache_dir = project / ".doneproof" / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "mutations.json").write_text(json.dumps({old_key: "killed"}) + "\n", encoding="utf-8")
    result = run_check(project, since="", quick=False)
    assert result["mutants"]["cache_hits"] == 0
    assert result["mutants"]["survived"] >= 1
    assert result["verdict"] == "FAIL"


def test_mutant_pytest_is_confined_to_its_own_copy(tmp_path: Path, monkeypatch) -> None:
    # Regression: mutants run inside fresh copies under the OS temp root. Without bounding
    # pytest's config discovery, collection walks up into the shared temp parent and races
    # with sibling copies being deleted, producing "FileNotFoundError ... Interrupted"
    # (exit 2). That was silently counted as kills, so results changed between runs.
    import doneproof.mutation.runner as mr

    seen: list[list[str]] = []
    original = mr.execute_argv

    def spy(argv, *args, **kwargs):
        seen.append(list(argv))
        return original(argv, *args, **kwargs)

    monkeypatch.setattr(mr, "execute_argv", spy)
    project = write_project(tmp_path / "proj", FILES, _cfg())
    run_check(project, since="", quick=False)

    assert seen, "mutation must actually execute the test command"
    for argv in seen:
        joined = " ".join(argv)
        assert "--confcutdir" in joined, argv
        assert "no:cacheprovider" in joined, argv

