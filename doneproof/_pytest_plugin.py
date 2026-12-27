"""Pytest plugin loaded by DoneProof subprocesses to record exact node outcomes."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_results: dict[str, dict[str, Any]] = {}
_collect_errors: list[str] = []
_report_path: str | None = None
_exitstatus: int | None = None


def pytest_addoption(parser: Any) -> None:
    group = parser.getgroup("doneproof")
    group.addoption("--doneproof-report", action="store", default=None, help="Write DoneProof JSON node report")


def pytest_configure(config: Any) -> None:
    global _report_path, _results, _collect_errors
    _report_path = config.getoption("--doneproof-report")
    _results = {}
    _collect_errors = []


def _longrepr(report: Any) -> str:
    text = getattr(report, "longreprtext", None)
    if text:
        return str(text)[:12000]
    try:
        return str(report.longrepr)[:12000]
    except Exception:
        return ""


def pytest_collectreport(report: Any) -> None:
    if report.failed:
        _collect_errors.append(_longrepr(report))


def pytest_runtest_logreport(report: Any) -> None:
    node = report.nodeid
    rec = _results.setdefault(node, {"outcome": "unknown", "longrepr": ""})
    if report.when == "call":
        outcome = report.outcome
        if hasattr(report, "wasxfail"):
            outcome = "xfailed" if report.skipped else "xpassed"
        rec["outcome"] = outcome
        if report.failed:
            rec["longrepr"] = _longrepr(report)
    elif report.when == "setup":
        if report.failed:
            rec["outcome"] = "error"
            rec["longrepr"] = _longrepr(report)
        elif report.skipped and rec["outcome"] == "unknown":
            rec["outcome"] = "skipped"
    elif report.when == "teardown" and report.failed:
        rec["outcome"] = "error"
        rec["longrepr"] = _longrepr(report) or rec.get("longrepr", "")


def pytest_sessionfinish(session: Any, exitstatus: Any) -> None:
    global _exitstatus
    _exitstatus = int(exitstatus)
    if not _report_path:
        return
    data = {
        "nodes": _results,
        "collect_errors": _collect_errors,
        "exitstatus": int(exitstatus),
    }
    path = Path(_report_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
