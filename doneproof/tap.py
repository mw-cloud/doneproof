"""Turn Node's default TAP reporter into per-test node results.

Only `node --test` (TAP) is understood. Other JS runners (jest, vitest, mocha) print
different formats, so DoneProof keeps the exit-code-only mode for them rather than
inventing pass/fail counts.
"""

from __future__ import annotations

import re
from typing import Any

_TAP_RESULT = re.compile(r"^\s*(not ok|ok)\s+(\d+)\s*(?:-\s*(.*))?$")
_TAP_PLAN = re.compile(r"^1\.\.(\d+)\s*$")
_TAP_DIRECTIVE = re.compile(r"#\s*(skip|todo)\b", re.IGNORECASE)
_TAP_SUMMARY = {
    "tests": re.compile(r"^#\s*tests\s+(\d+)\s*$"),
    "pass": re.compile(r"^#\s*pass\s+(\d+)\s*$"),
    "fail": re.compile(r"^#\s*fail\s+(\d+)\s*$"),
    "skipped": re.compile(r"^#\s*skipped\s+(\d+)\s*$"),
    "todo": re.compile(r"^#\s*todo\s+(\d+)\s*$"),
}


def _clean_name(raw: str) -> str:
    text = (raw or "").strip()
    directive = _TAP_DIRECTIVE.search(text)
    if directive:
        text = text[: directive.start()].strip()
    return text or "unnamed test"


def parse_node_test_tap(stdout: str) -> dict[str, Any] | None:
    """Return {"nodes", "summary"} when the output is node:test TAP, else None."""
    if not stdout:
        return None
    nodes: dict[str, dict[str, Any]] = {}
    summary: dict[str, int] = {}
    seen: dict[str, int] = {}
    for line in stdout.splitlines():
        summary_match = None
        for key, pattern in _TAP_SUMMARY.items():
            summary_match = pattern.match(line)
            if summary_match:
                summary[key] = int(summary_match.group(1))
                break
        if summary_match:
            continue
        result = _TAP_RESULT.match(line)
        if not result:
            continue
        status, _index, raw_name = result.groups()
        name = _clean_name(raw_name or "")
        if status == "not ok":
            outcome = "failed"
        elif _TAP_DIRECTIVE.search(raw_name or ""):
            outcome = "skipped"
        else:
            outcome = "passed"
        count = seen.get(name, 0) + 1
        seen[name] = count
        node_id = name if count == 1 else f"{name} #{count}"
        nodes[node_id] = {"outcome": outcome}
    if not nodes:
        return None
    if "tests" not in summary:
        # Some Node releases emit the TAP plan and result lines without the trailing
        # "# tests N" summary block. Fall back to the plan line so real per-test results
        # are still counted instead of silently degrading to exit-code mode.
        plan = None
        for line in stdout.splitlines():
            plan_match = _TAP_PLAN.match(line)
            if plan_match:
                plan = int(plan_match.group(1))
        if plan is None:
            return None
        summary["tests"] = plan
    return {"nodes": nodes, "summary": summary}
