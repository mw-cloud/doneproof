"""Generate a ~10,000-line Python project and measure real DoneProof checks.

Usage: python benchmark/perf_10k.py [--out benchmark/PERF_10K.md] [--keep DIR]
The generated project is temporary unless --keep is given.
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
from pathlib import Path

import yaml

from doneproof.config import DEFAULT_CONFIG, init_project
from doneproof.engine import run_check
from doneproof.util import production_py_files, test_files

MODULES = 100
FUNCS_PER_MODULE = 8
TEST_FILES = 20
MAX_MUTANTS = 120
JOBS = 4


def _production_source(mi: int) -> str:
    lines = [f'"""Generated module {mi}."""', ""]
    for fi in range(FUNCS_PER_MODULE):
        base = mi * 100 + fi
        lines += [
            f"def compute_{mi}_{fi}(x):",
            f"    total = x + {base % 17 + 1}",
            "    total = total * 2",
            "    if total > 20:",
            f"        total = total - {fi + 1}",
            "    if total < 0:",
            "        total = total + 7",
            "    return total",
            "",
            f"def combine_{mi}_{fi}(a, b):",
            "    value = a + b",
            "    if value > 10:",
            "        value = value - 2",
            "    return value * 3",
            "",
        ]
    return "\n".join(lines)


def _test_source(ti: int) -> str:
    lines = ["import pytest", ""]
    mods = [ti * 5 + k for k in range(5)]
    for mi in mods:
        lines.append(f"from app.mod_{mi:03d} import compute_{mi}_0, compute_{mi}_1, combine_{mi}_0")
    lines.append("")
    for mi in mods:
        for fi in (0, 1):
            offset = mi * 100 + fi
            add = offset % 17 + 1
            lines += [
                f"@pytest.mark.parametrize('x', [-5, -1, 0, 1, 3, 7, 12, 25, 40])",
                f"def test_compute_{mi}_{fi}(x):",
                f"    total = (x + {add}) * 2",
                "    if total > 20:",
                f"        total -= {fi + 1}",
                "    if total < 0:",
                "        total += 7",
                f"    assert compute_{mi}_{fi}(x) == total",
                "",
            ]
        lines += [
            "@pytest.mark.parametrize('a,b', [(0, 0), (1, 2), (5, 6), (10, 15), (-3, 4)])",
            f"def test_combine_{mi}_0(a, b):",
            "    value = a + b",
            "    if value > 10:",
            "        value -= 2",
            f"    assert combine_{mi}_0(a, b) == value * 3",
            "",
        ]
    return "\n".join(lines)


def generate_project(dest: Path) -> dict[str, int]:
    app = dest / "app"
    tests = dest / "tests"
    app.mkdir(parents=True, exist_ok=True)
    tests.mkdir(parents=True, exist_ok=True)
    (app / "__init__.py").write_text("", encoding="utf-8")
    for mi in range(MODULES):
        (app / f"mod_{mi:03d}.py").write_text(_production_source(mi), encoding="utf-8", newline="\n")
    for ti in range(TEST_FILES):
        (tests / f"test_batch_{ti:02d}.py").write_text(_test_source(ti), encoding="utf-8", newline="\n")
    prod = production_py_files(dest)
    tf = test_files(dest)
    prod_lines = sum(len(p.read_text(encoding="utf-8").splitlines()) for p in prod)
    test_lines = sum(len(p.read_text(encoding="utf-8").splitlines()) for p in tf)
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    cfg["since"] = ""
    # Baseline suite takes ~5s here; keep a wide margin so slow-but-valid runs are not counted as timeout kills.
    cfg["mutation"].update({"max_mutants": MAX_MUTANTS, "jobs": JOBS, "timeout_ms": 30000})
    (dest / ".doneproof").mkdir(parents=True, exist_ok=True)
    (dest / ".doneproof" / "config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8", newline="\n")
    init_project(dest)
    return {
        "production_files": len(prod), "test_files": len(tf),
        "production_lines": prod_lines, "test_lines": test_lines,
        "total_lines": prod_lines + test_lines,
    }


def _timed(root: Path, **kwargs: object) -> tuple[dict, float]:
    started = time.perf_counter()
    result = run_check(root, since="", **kwargs)
    return result, round(time.perf_counter() - started, 3)


def _row(label: str, result: dict, wall: float) -> dict:
    mut = result.get("mutants") or {}
    tests = result.get("tests") or {}
    cmd = (result.get("commands") or [{}])[0]
    return {
        "run": label,
        "wall_s": wall,
        "verdict": result.get("verdict"),
        "tests_passed": tests.get("passed"),
        "test_cmd_ms": cmd.get("duration_ms"),
        "mutation_ms": mut.get("duration_ms"),
        "mutants_total": mut.get("total"),
        "mutants_killed": mut.get("killed"),
        "mutants_survived": mut.get("survived"),
        "cache_hits": mut.get("cache_hits"),
        "timeout_kills": mut.get("timeout_kills"),
        "mkr": mut.get("mkr"),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="benchmark/PERF_10K.md")
    ap.add_argument("--keep", default=None)
    args = ap.parse_args()
    if args.keep:
        dest = Path(args.keep).resolve()
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        tmp_ctx = None
    else:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="doneproof-perf10k-")
        dest = Path(tmp_ctx.name) / "repo"
    try:
        stats = generate_project(dest)
        rows = []
        r, w = _timed(dest, quick=True)
        rows.append(_row("quick (cold)", r, w))
        r, w = _timed(dest, quick=True)
        rows.append(_row("quick (warm)", r, w))
        shutil.rmtree(dest / ".doneproof" / "cache", ignore_errors=True)
        r, w = _timed(dest, quick=False, max_mutants=MAX_MUTANTS, jobs=JOBS)
        rows.append(_row("full cold (mutation cache empty)", r, w))
        r, w = _timed(dest, quick=False, max_mutants=MAX_MUTANTS, jobs=JOBS)
        rows.append(_row("full warm (mutation cache hit)", r, w))
        out = [
            "# DoneProof 10k-line performance measurement",
            "",
            "Measured by `python benchmark/perf_10k.py` on the machine below; every row is a real `run_check` call.",
            "",
            f"- Python: {__import__('sys').version.split()[0]} on {__import__('platform').system()} ({__import__('os').cpu_count()} logical CPUs)",
            f"- Generated project: {stats['production_files']} production modules / {stats['production_lines']} lines + "
            f"{stats['test_files']} test files / {stats['test_lines']} lines = **{stats['total_lines']} lines**",
            f"- Full-check settings: mutation.max_mutants={MAX_MUTANTS}, jobs={JOBS}, timeout_ms=30000, since=\"\"",
            "",
            "| Run | Wall (s) | Verdict | Tests passed | Test cmd (ms) | Mutation (ms) | Mutants (total/killed/survived) | Timeout kills | Cache hits | MKR |",
            "|---|---:|---|---:|---:|---:|---|---:|---:|---:|",
        ]
        for row in rows:
            out.append(
                f"| {row['run']} | {row['wall_s']:.3f} | {row['verdict']} | {row['tests_passed']} | {row['test_cmd_ms']} | "
                f"{row['mutation_ms']} | {row['mutants_total']}/{row['mutants_killed']}/{row['mutants_survived']} | "
                f"{row['timeout_kills']} | {row['cache_hits']} | {row['mkr']} |"
            )
        out += ["", "Notes: quick mode still runs the real pytest command plus stub hunting; it only skips mutation and oracle. "
                    "Cold full-check mutation time is bounded by max_mutants; the warm row shows the per-mutant cache. "
                    "timeout_ms is 30s (baseline suite is ~5s) so slow-but-passing mutants are not misclassified as killed.", ""]
        if args.out:
            Path(args.out).write_text("\n".join(out), encoding="utf-8", newline="\n")
        print("\n".join(out))
        return 0
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
