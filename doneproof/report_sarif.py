from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import __version__

RULES = [
    ("DP001", "tamper", "Test or test-configuration tampering", "error"),
    ("DP002", "tests-failed", "Test command or test case failed", "error"),
    ("DP003", "contract", "Executable contract criterion is uncovered or failing", "error"),
    ("DP004", "mutation-survivor", "A code mutant survived the test suite", "error"),
    ("DP005", "oracle-disagreement", "Independent oracle disagreed or property failed", "error"),
    ("DP006", "unsupported-claim", "Agent claim is not supported by executed evidence", "error"),
    ("DP007", "suspicious-stub", "Stub hunter or test-suite heuristic flagged suspicious code", "warning"),
    ("DP008", "no-tests", "No tests executed or collected", "error"),
    ("DP009", "review", "DoneProof verdict requires human review", "warning"),
]
RULE_INDEX = {r[0]: i for i, r in enumerate(RULES)}
LOC_RE = re.compile(r"^([^\s:]+\.(?:py|toml|ini|cfg|yml|yaml))(?::(\d+))?")


def _location(uri: str | None, line: int | None = None) -> list[dict[str, Any]]:
    if not uri:
        return []
    physical: dict[str, Any] = {"artifactLocation": {"uri": uri.replace("\\", "/")}}
    if line:
        physical["region"] = {"startLine": max(1, int(line))}
    return [{"physicalLocation": physical}]


def _result(rule_id: str, message: str, uri: str | None = None, line: int | None = None) -> dict[str, Any]:
    rule = RULES[RULE_INDEX[rule_id]]
    out: dict[str, Any] = {
        "ruleId": rule_id,
        "ruleIndex": RULE_INDEX[rule_id],
        "level": rule[3],
        "message": {"text": message},
    }
    locs = _location(uri, line)
    if locs:
        out["locations"] = locs
    return out


def _node_location(nodeid: str) -> tuple[str | None, int | None]:
    if "::" in nodeid and (".py" in nodeid.split("::", 1)[0]):
        return nodeid.split("::", 1)[0], 1
    return None, None


def render_sarif(manifest: dict[str, Any]) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    tests = manifest.get("tests", {}) or {}
    mutants = manifest.get("mutants", {}) or {}
    oracle = manifest.get("oracle", {}) or {}
    contract = manifest.get("contract") or {}
    claims = manifest.get("claims") or []
    stubs = manifest.get("stubs") or []

    for finding in tests.get("tamper") or []:
        m = LOC_RE.match(str(finding))
        uri = m.group(1) if m else None
        line = int(m.group(2)) if m and m.group(2) else None
        results.append(_result("DP001", f"TAMPER: {finding}", uri, line))

    for node in tests.get("failed_nodes") or []:
        nodeid = node.get("node", "")
        uri, line = _node_location(nodeid)
        results.append(_result("DP002", f"Test {node.get('outcome', 'failed')}: {nodeid}", uri, line))
    if not tests.get("failed_nodes"):
        for cmd in manifest.get("commands") or []:
            if cmd.get("exit") not in (0, None):
                results.append(_result("DP002", f"Test command exited {cmd.get('exit')}: {cmd.get('cmd')}"))
                break
    if tests.get("counts_known", True) and tests.get("passed", 0) == 0 and not tests.get("failed_nodes"):
        results.append(_result("DP008", "No tests were executed successfully."))

    for crit in (contract.get("criteria") or []):
        if crit.get("status") in {"UNCOVERED", "FAILED"}:
            uri = None
            line = None
            ref = crit.get("test_ref") or ""
            if "::" in ref:
                uri = ref.split("::", 1)[0]
                line = 1
            results.append(_result("DP003", f"{crit.get('id')} {crit.get('status')}: {crit.get('reason')} — {crit.get('statement')}", uri, line))

    for mutant in (mutants.get("survivors") or []):
        results.append(_result(
            "DP004",
            f"Surviving mutant {mutant.get('op')} at {mutant.get('file')}:{mutant.get('line')}: {mutant.get('original')} -> {mutant.get('replacement')}",
            mutant.get("file"), int(mutant.get("line") or 1),
        ))

    for disagreement in (oracle.get("disagreements") or []):
        uri, line = _node_location(str(disagreement.get("test") or ""))
        inp = disagreement.get("input")
        results.append(_result(
            "DP005",
            f"Oracle disagreement: input={inp!r}, a={disagreement.get('a')}, b={disagreement.get('b')}",
            uri, line,
        ))

    for claim in claims:
        if not claim.get("supported"):
            results.append(_result("DP006", f"UNSUPPORTED_CLAIM: {claim.get('text')} — {claim.get('reason')}"))

    for finding in tests.get("suspicious") or []:
        m = LOC_RE.match(str(finding))
        uri = m.group(1) if m else None
        line = int(m.group(2)) if m and m.group(2) else None
        results.append(_result("DP007", f"Suspicious test pattern: {finding}", uri, line))
    for stub in stubs:
        results.append(_result(
            "DP007", f"{stub.get('kind')}: {stub.get('detail')}", stub.get("file"), int(stub.get("line") or 1),
        ))

    verdict = manifest.get("verdict")
    if verdict != "PASS" and not results:
        results.append(_result("DP009", f"DoneProof verdict {verdict}: " + "; ".join(manifest.get("reasons") or ["no specific finding"])))

    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {
                "driver": {
                    "name": "DoneProof",
                    "version": __version__,
                    "rules": [
                        {
                            "id": rid,
                            "name": slug,
                            "shortDescription": {"text": desc},
                            "fullDescription": {"text": desc},
                            "defaultConfiguration": {"level": level},
                        }
                        for rid, slug, desc, level in RULES
                    ],
                }
            },
            "automationDetails": {"id": f"doneproof/{manifest.get('run_id', 'run')}"},
            "results": results,
            "properties": {
                "verdict": manifest.get("verdict"),
                "quick": bool(manifest.get("quick")),
                "reasons": manifest.get("reasons", []),
            },
        }],
    }
