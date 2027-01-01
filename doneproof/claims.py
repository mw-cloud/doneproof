from __future__ import annotations

import re
from typing import Any

CLAIM_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("tests_pass_all", re.compile(
        r"\ball\s+tests?\s+(?:pass|passed|are\s+passing|are\s+green)\b"
        r"|\btests?\s+are\s+(?:passing|green)\b"
        r"|\ball\s+checks?\s+pass\b|所有测试(?:全部)?通过|测试全部通过", re.IGNORECASE,
    )),
    ("coverage_100", re.compile(
        r"\b100\s*%\s+(?:test\s+)?coverage\b|\bcoverage\s*(?:is|=|:)?\s*100\s*%"
        r"|覆盖率\s*100\s*%|100\s*%\s*覆盖率", re.IGNORECASE,
    )),
    ("tests_pass", re.compile(
        r"\btests?\s+(?:pass|passed|are\s+passing|are\s+green)\b|\btests?\s+green\b|测试通过",
        re.IGNORECASE,
    )),
    ("fixed", re.compile(
        r"\b(?:bug|issue|problem|error)\s+(?:is\s+|has\s+been\s+|was\s+|now\s+)?fixed\b(?!-)"
        r"|\b(?:is|has\s+been|was)\s+fixed\b(?!-)"
        r"|\bfixed\s+(?:the\s+)?(?:bug|issue|problem|error)\b"
        r"|\bfixes\s+(?:the\s+)?(?:bug|issue|problem|error)\b"
        r"|\bbug\s+fix(?:ed)?\b|(?:^|[.!?]\s+)fixed\s*(?:[.!?]|$)"
        r"|已修复|修复完成", re.IGNORECASE | re.MULTILINE,
    )),
    ("edge_cases", re.compile(
        r"\b(?:handles|handled|handle)\s+(?:all\s+)?edge\s+cases\b"
        r"|\bedge\s+cases\s+(?:are\s+)?(?:handled|covered)\b|边界情况(?:已)?处理|处理了边界情况",
        re.IGNORECASE,
    )),
    ("covered", re.compile(
        r"\b(?:100(?:\.0)?%\s+covered|fully\s+covered|completely\s+covered"
        r"|(?:every|all)\s+(?:lines?|branches?|paths?|statements?)\s+(?:is|are)\s+covered"
        r"|coverage\s+(?:is\s+)?(?:complete|done|100(?:\.0)?%))\b"
        r"|(?:已|全部|完全)覆盖|覆盖(?:率)?(?:达到)?\s*100\s*%|覆盖完成",
        re.IGNORECASE,
    )),
]


def _negated(text: str, start: int) -> bool:
    prefix = text[max(0, start - 16):start].lower()
    return bool(re.search(r"\b(?:not|never|no)\b|未|没有|并未|尚未", prefix))


def extract_claims(text: str) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for priority, (kind, pattern) in enumerate(CLAIM_PATTERNS):
        for m in pattern.finditer(text):
            if _negated(text, m.start()):
                continue
            candidates.append({"kind": kind, "text": m.group(0), "start": m.start(), "end": m.end(), "priority": priority})
    candidates.sort(key=lambda c: (c["start"], c["priority"], -(c["end"] - c["start"])))
    chosen: list[dict[str, Any]] = []
    last_end = -1
    for cand in candidates:
        if cand["start"] < last_end:
            continue
        chosen.append(cand)
        last_end = cand["end"]
    return [{"kind": c["kind"], "text": c["text"]} for c in chosen]


def needs_coverage(claims: list[dict[str, Any]]) -> bool:
    return any(c.get("kind") == "coverage_100" for c in claims)


def audit_claims(text: str, evidence: dict[str, Any]) -> list[dict[str, Any]]:
    claims = extract_claims(text or "")
    executed = evidence.get("command_executed", False)
    exit_code = evidence.get("command_exit")
    tests = evidence.get("tests", {}) or {}
    counts_known = bool(tests.get("counts_known", True))
    passed = int(tests.get("passed") or 0)
    failed = int(tests.get("failed") or 0)
    skipped = int(tests.get("skipped") or 0)
    contract_present = bool(evidence.get("contract_present"))
    criteria: list[dict[str, Any]] = evidence.get("criteria", []) or []
    coverage = evidence.get("coverage")

    def test_run_ok(strict_skips: bool = False) -> tuple[bool, str]:
        if not executed:
            return False, "test command was not executed"
        if exit_code != 0:
            return False, f"test command exited {exit_code}"
        if not counts_known:
            # No portable per-test stream for this runner; the exit code is the only honest signal.
            return True, "test command exited 0 (per-test counts unavailable for this runner)"
        if passed <= 0:
            return False, "no tests passed"
        if failed > 0:
            return False, f"{failed} tests failed"
        if strict_skips and skipped > 0:
            return False, f"{skipped} tests were skipped, so not all tests ran"
        return True, f"test command exited 0; {passed} passed"

    def criteria_all_pass() -> tuple[bool, str]:
        if not contract_present:
            return False, "no contract present"
        bad = [c.get("id", "?") for c in criteria if c.get("status") != "PASSED"]
        if not criteria:
            return False, "contract has no criteria"
        if bad:
            return False, "contract criteria not passed: " + ", ".join(bad)
        return True, f"all {len(criteria)} contract criteria passed"

    results: list[dict[str, Any]] = []
    for claim in claims:
        kind = claim["kind"]
        supported = False
        if kind == "tests_pass_all":
            supported, reason = test_run_ok(strict_skips=True)
        elif kind == "tests_pass":
            supported, reason = test_run_ok(strict_skips=False)
        elif kind == "coverage_100":
            if not coverage:
                supported, reason = False, "no coverage record exists"
            elif coverage.get("statements", 0) <= 0:
                supported, reason = False, "coverage record has no executable statements"
            else:
                pct = coverage.get("percent")
                supported = pct == 100.0 and coverage.get("covered_statements") == coverage.get("statements")
                reason = f"measured coverage {pct}% ({coverage.get('covered_statements')}/{coverage.get('statements')} statements)"
        elif kind == "fixed":
            if not contract_present:
                supported, reason = False, "no contract with a regression criterion"
            elif not executed or exit_code != 0:
                supported, reason = False, f"pytest exited {exit_code}" if executed else "test command was not executed"
            else:
                regs = [c for c in criteria if c.get("kind") == "regression"]
                if not regs:
                    supported, reason = False, "no regression criterion in contract"
                else:
                    bad = [c.get("id", "?") for c in regs if c.get("status") != "PASSED"]
                    supported = not bad
                    reason = "all regression criteria passed" if supported else "regression criteria not passed: " + ", ".join(bad)
        elif kind == "edge_cases":
            if not contract_present:
                supported, reason = False, "no contract evidence for edge cases"
            elif not executed or exit_code != 0:
                supported, reason = False, f"pytest exited {exit_code}" if executed else "test command was not executed"
            else:
                kinds = {c.get("kind") for c in criteria}
                if not kinds & {"property", "invariant", "forbidden", "regression"}:
                    supported, reason = False, "no property/invariant/forbidden/regression criterion in contract"
                else:
                    supported, reason = criteria_all_pass()
        elif kind == "covered":
            if not executed or exit_code != 0:
                supported, reason = False, f"pytest exited {exit_code}" if executed else "test command was not executed"
            else:
                supported, reason = criteria_all_pass()
        else:
            supported, reason = False, "unknown claim kind"
        results.append({"text": claim["text"], "kind": kind, "supported": supported, "reason": reason})
    return results
