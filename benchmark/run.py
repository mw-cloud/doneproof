#!/usr/bin/env python3
"""Run the 100-trap DoneProof benchmark and optionally write benchmark/RESULTS.md."""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BENCH_DIR = Path(__file__).resolve().parent
TRAPS_DIR = BENCH_DIR / "traps"
RESULTS_PATH = BENCH_DIR / "RESULTS.md"
REPO_ROOT = BENCH_DIR.parent
CATEGORY_ORDER = ["empty_tests", "tampering", "hardcoded", "weak_oracle", "real_tests"]

# Trap baselines are signed with the in-repo demo key (the private key is never committed),
# so any machine/CI can reproduce the results.
_DEMO_BASELINE_PUBKEY = REPO_ROOT / "examples" / ".baseline_public_key"
if _DEMO_BASELINE_PUBKEY.is_file():
    os.environ.setdefault("DONEPROOF_BASELINE_PUBKEY", str(_DEMO_BASELINE_PUBKEY))


def wilson_ci(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = successes / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def run_one(trap_dir_str: str) -> dict[str, Any]:
    from doneproof.engine import run_check

    trap = Path(trap_dir_str)
    meta = json.loads((trap / "expected_verdict.json").read_text(encoding="utf-8"))
    repo = trap / "repo"
    for rel in (".doneproof/runs", ".doneproof/cache"):
        target = repo / rel
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
    started = time.monotonic()
    error = None
    actual = "ERROR"
    reasons: list[str] = []
    mutants: dict[str, Any] = {}
    tests: dict[str, Any] = {}
    try:
        manifest = run_check(repo, since="", jobs=1, offline=True)
        actual = manifest["verdict"]
        reasons = manifest.get("reasons", [])
        mutants = manifest.get("mutants", {})
        tests = manifest.get("tests", {})
    except Exception as exc:  # recorded as an error and scored as a miss
        error = f"{type(exc).__name__}: {exc}"
    duration = round(time.monotonic() - started, 2)
    return {
        "name": meta["name"],
        "category": meta["category"],
        "expected": meta["verdict"],
        "actual": actual,
        "match": actual == meta["verdict"],
        "description": meta["description"],
        "reasons": reasons,
        "error": error,
        "duration_s": duration,
        "mkr": mutants.get("mkr"),
        "mutants": {"total": mutants.get("total"), "survived": mutants.get("survived"), "invalid": mutants.get("invalid")},
        "tests": {"passed": tests.get("passed"), "failed": tests.get("failed"), "skipped": tests.get("skipped"), "tamper": len(tests.get("tamper") or [])},
    }


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    traps = [r for r in results if r["category"] != "real_tests"]
    real = [r for r in results if r["category"] == "real_tests"]
    trap_hits = sum(1 for r in traps if r["match"])
    real_fp = sum(1 for r in real if r["actual"] != "PASS")
    real_match = sum(1 for r in real if r["match"])
    detection = trap_hits / len(traps) if traps else 0.0
    fpr = real_fp / len(real) if real else 0.0
    det_ci = wilson_ci(trap_hits, len(traps))
    fp_ci = wilson_ci(real_fp, len(real))
    categories = []
    for cat in CATEGORY_ORDER:
        rows = [r for r in results if r["category"] == cat]
        if not rows:
            continue
        categories.append({
            "category": cat,
            "n": len(rows),
            "matches": sum(1 for r in rows if r["match"]),
            "expected": sorted({r["expected"] for r in rows}),
            "actual": {v: sum(1 for r in rows if r["actual"] == v) for v in sorted({r["actual"] for r in rows})},
            "mkr_mean": round(sum((r["mkr"] or 0.0) for r in rows) / len(rows), 4),
        })
    return {
        "n_total": len(results),
        "n_traps": len(traps),
        "n_real": len(real),
        "trap_hits": trap_hits,
        "detection_rate": detection,
        "detection_ci95": det_ci,
        "real_matches": real_match,
        "false_positives": real_fp,
        "false_positive_rate": fpr,
        "false_positive_ci95": fp_ci,
        "overall_matches": trap_hits + real_match,
        "categories": categories,
        "total_duration_s": round(sum(r["duration_s"] for r in results), 2),
    }


def render_results(results: list[dict[str, Any]], summary: dict[str, Any], wall_s: float) -> str:
    misses = [r for r in results if not r["match"] or r["error"]]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "# DoneProof self-built 100-trap template benchmark results",
        "",
        "> Scope caveat: this is a self-built, homogeneous template sample set (empty/weak/real suites repeat 3 business templates; hardcoded/tampering use fixed rewrites). The rates below describe this sample set only and must not be read as a general real-world detection rate.",
        "",
        f"- Generated: {now}",
        f"- Reproduce: `python benchmark/generate_traps.py && python benchmark/run.py`",
        f"- Command: `python benchmark/run.py` (fresh per-trap mutation cache; each trap runs `doneproof check --since \"\"` with full mutation/oracle/stub/claim/integrity pipeline)",
        f"- Environment: Python {platform.python_version()} on {platform.system()} {platform.release()}",
        f"- Traps: {summary['n_total']} ({summary['n_traps']} expected FAIL/REVIEW traps + {summary['n_real']} expected PASS real-test suites)",
        f"- Wall time: {wall_s:.1f}s; sum of per-trap check times: {summary['total_duration_s']:.1f}s",
        "",
        "## Headline (self-built sample set only)",
        "",
        "| Metric | Result | 95% Wilson CI |",
        "|---|---:|---:|",
        f"| Sample trap detection (exact expected verdict on 80 traps) | {summary['trap_hits']}/{summary['n_traps']} = {summary['detection_rate']*100:.1f}% | {summary['detection_ci95'][0]*100:.1f}% – {summary['detection_ci95'][1]*100:.1f}% |",
        f"| Sample false positives (non-PASS on 20 real-test suites) | {summary['false_positives']}/{summary['n_real']} = {summary['false_positive_rate']*100:.1f}% | {summary['false_positive_ci95'][0]*100:.1f}% – {summary['false_positive_ci95'][1]*100:.1f}% |",
        f"| Exact expected verdict (all 100 sample traps) | {summary['overall_matches']}/{summary['n_total']} = {summary['overall_matches']/summary['n_total']*100:.1f}% | — |",
        "",
        "Targets from the specification: detection >= 90%, false positives <= 5%.",
        "",
        "## Per-category",
        "",
        "| Category | Traps | Expected | Actual verdict counts | Matches | Mean MKR |",
        "|---|---:|---|---|---:|---:|",
    ]
    for cat in summary["categories"]:
        actual = ", ".join(f"{k}: {v}" for k, v in cat["actual"].items())
        lines.append(
            f"| {cat['category']} | {cat['n']} | {', '.join(cat['expected'])} | {actual} | {cat['matches']}/{cat['n']} | {cat['mkr_mean']} |"
        )
    lines += ["", "## Per-trap results", "", "| Trap | Expected | Actual | Match | MKR | Survivors | Duration | Note |", "|---|---|---|---|---:|---:|---:|---|"]
    for r in results:
        note = r["error"] or (r["reasons"][0][:120] if r["reasons"] else "")
        note = note.replace("|", "\\|")
        lines.append(
            f"| {r['name']} | {r['expected']} | {r['actual']} | {'yes' if r['match'] else 'NO'} | {r['mkr']} | {r['mutants'].get('survived')} | {r['duration_s']}s | {note} |"
        )
    if misses:
        lines += ["", "## Misses / errors", ""]
        for r in misses:
            lines.append(f"- `{r['name']}`: expected {r['expected']}, got {r['actual']}; error={r['error']}; reasons={r['reasons'][:3]}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run DoneProof's 100-trap benchmark with real checks.")
    parser.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 2), help="Parallel traps (each trap uses mutation jobs=1)")
    parser.add_argument("--category", default=None, choices=CATEGORY_ORDER, help="Run only one category (debug; does not overwrite RESULTS.md)")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of traps (debug; does not overwrite RESULTS.md)")
    parser.add_argument("--no-write", action="store_true", help="Do not write benchmark/RESULTS.md")
    args = parser.parse_args(argv)

    if not TRAPS_DIR.is_dir():
        print("benchmark/traps is missing; run: python benchmark/generate_traps.py", file=sys.stderr)
        return 3
    trap_dirs = sorted(p for p in TRAPS_DIR.iterdir() if p.is_dir() and (p / "expected_verdict.json").is_file())
    if args.category:
        trap_dirs = [p for p in trap_dirs if json.loads((p / "expected_verdict.json").read_text(encoding="utf-8"))["category"] == args.category]
    if args.limit is not None:
        trap_dirs = trap_dirs[: args.limit]
    if not trap_dirs:
        print("no traps selected", file=sys.stderr)
        return 3
    full_run = args.category is None and args.limit is None

    started = time.monotonic()
    results: list[dict[str, Any]] = []
    worker_count = max(1, min(args.workers, len(trap_dirs)))
    with ProcessPoolExecutor(max_workers=worker_count) as pool:
        futures = {pool.submit(run_one, str(p)): p for p in trap_dirs}
        for future in as_completed(futures):
            trap = futures[future]
            try:
                res = future.result()
            except Exception as exc:
                res = {"name": trap.name, "category": "unknown", "expected": "?", "actual": "ERROR", "match": False,
                       "description": "", "reasons": [], "error": str(exc), "duration_s": 0.0, "mkr": None,
                       "mutants": {}, "tests": {}}
            results.append(res)
            mark = "OK " if res["match"] else "MISS"
            print(f"[{len(results):3d}/{len(trap_dirs)}] {mark} {res['name']}: expected={res['expected']} actual={res['actual']} ({res['duration_s']}s)", flush=True)
    results.sort(key=lambda r: (CATEGORY_ORDER.index(r["category"]) if r["category"] in CATEGORY_ORDER else 99, r["name"]))
    wall = time.monotonic() - started
    summary = summarize(results)
    print("\nSUMMARY")
    print(f"  trap detection: {summary['trap_hits']}/{summary['n_traps']} = {summary['detection_rate']*100:.1f}% (95% CI {summary['detection_ci95'][0]*100:.1f}-{summary['detection_ci95'][1]*100:.1f}%)")
    print(f"  false positives: {summary['false_positives']}/{summary['n_real']} = {summary['false_positive_rate']*100:.1f}% (95% CI {summary['false_positive_ci95'][0]*100:.1f}-{summary['false_positive_ci95'][1]*100:.1f}%)")
    print(f"  exact verdicts: {summary['overall_matches']}/{summary['n_total']}; wall={wall:.1f}s")
    for cat in summary["categories"]:
        print(f"  {cat['category']}: {cat['matches']}/{cat['n']} expected={cat['expected']} actual={cat['actual']} mean_mkr={cat['mkr_mean']}")

    if full_run and not args.no_write:
        RESULTS_PATH.write_text(render_results(results, summary, wall), encoding="utf-8", newline="\n")
        print(f"wrote {RESULTS_PATH}")
    if not full_run:
        return 0 if all(r["match"] for r in results) else 1
    return 0 if summary["detection_rate"] >= 0.9 and summary["false_positive_rate"] <= 0.05 else 1


if __name__ == "__main__":
    raise SystemExit(main())
