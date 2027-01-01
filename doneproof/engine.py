from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .bundle import build_bundle
from .changes import changed_lines as resolve_changed_lines
from .claims import audit_claims, extract_claims, needs_coverage
from .config import config_path, contract_path, load_config, runs_dir
from .contract import evaluate_criteria, load_contract
from .errors import ConfigError
from .integrity import check_integrity
from .mutation.runner import run_mutation
from .oracle import oracle_excluded_files, run_oracle, validate_oracle_config
from .report_html import render_html
from .report_sarif import render_sarif
from .runner import pytest_config_decision, run_baseline_tests, summarize_nodes
from .stubs import scan_stubs
from .util import dump_json, env_info, git_info, new_run_id, normalize_output, now_iso, sha256_text

_UNSET = object()


class CheckResult(dict):
    """Manifest dict with out-of-band paths (not part of the signed payload)."""

    def __init__(self, *args: Any, run_dir: Path, bundle_path: Path, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.run_dir = run_dir
        self.bundle_path = bundle_path


def _empty_mutants(reason: str) -> dict[str, Any]:
    return {
        "enabled": True,
        "skipped": True,
        "skip_reason": reason,
        "total": 0, "killed": 0, "survived": 0, "equivalent": 0, "invalid": 0,
        "mkr": None, "survivors": [], "equivalent_mutants": [], "cache_hits": 0,
        "skipped_by_limit": 0, "duration_ms": 0, "operators": [], "files": [], "parse_errors": [],
    }


def verdict_exit_code(verdict: str) -> int:
    return {"PASS": 0, "FAIL": 1, "REVIEW": 2}.get(verdict, 2)


def _validate_language_features(root: Path, config: dict[str, Any]) -> None:
    """Fail closed on features that only have a Python implementation."""
    language = config.get("language") or "python"
    if language == "python":
        return
    if contract_path(root, config).exists():
        raise ConfigError(
            "doneproof.contract.yaml is only supported for language: python; "
            f"remove the contract or set language: python (current language: {language})"
        )
    oracle_mode = (config.get("oracle") or {}).get("mode", "none")
    if oracle_mode not in {None, "none"}:
        raise ConfigError(
            f"oracle.mode={oracle_mode!r} is only supported for language: python "
            f"(current language: {language}); set oracle.mode: none"
        )


def run_check(
    root: Path,
    *,
    since: Any = _UNSET,
    quick: bool = False,
    max_mutants: int | None = None,
    jobs: int | None = None,
    agent_message_path: Path | None = None,
    agent_message_text: str | None = None,
    offline: bool = False,
    allow_partial_mutants: bool = False,
) -> dict[str, Any]:
    root = Path(root).resolve()
    config = load_config(root)
    language = config.get("language") or "python"
    _validate_language_features(root, config)
    validate_oracle_config(root, config)
    run_id = new_run_id()
    run_dir = runs_dir(root) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    if agent_message_path is not None:
        try:
            message_text = Path(agent_message_path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise ConfigError(f"cannot read agent message {agent_message_path}: {exc}") from exc
    else:
        message_text = agent_message_text or ""

    claim_enabled = bool(config["claim_audit"].get("enabled", True))
    pre_claims = extract_claims(message_text) if claim_enabled else []
    measure_cov = claim_enabled and needs_coverage(pre_claims)

    since_value = config.get("since") if since is _UNSET else since
    changed = resolve_changed_lines(root, since_value, config)

    integrity = check_integrity(root, config)
    tamper = list(integrity["tamper"])
    suspicious_tests = list(integrity["suspicious"])

    report_path = run_dir / "pytest_report.json"
    coverage_data = run_dir / ".coverage"
    test_res = run_baseline_tests(
        root, config, report_path, with_coverage=measure_cov,
        coverage_data=coverage_data if measure_cov else None,
        offline=offline,
    )
    if coverage_data.exists():
        try:
            coverage_data.unlink()
        except OSError:
            pass
    nodes = test_res["nodes"]
    counts = summarize_nodes(nodes)
    counts_known = language == "python"
    tap_summary = None
    if not counts_known and not test_res["timed_out"]:
        # Node's default reporter emits TAP with per-test lines and a summary; that is real
        # per-test data, so use it. Runners with other output formats stay exit-code only.
        from .tap import parse_node_test_tap

        tap = parse_node_test_tap(test_res["stdout"])
        if tap is not None:
            nodes = tap["nodes"]
            counts = summarize_nodes(nodes)
            counts_known = True
            tap_summary = tap["summary"]
    failed_nodes = [
        {"node": node, "outcome": rec.get("outcome")}
        for node, rec in nodes.items()
        if rec.get("outcome") not in {"passed", "skipped", "xfailed"}
    ]
    if counts_known:
        tests = {
            "mode": "per-test",
            "counts_known": True,
            "passed": counts["passed"],
            "failed": counts["failed"] + counts["error"],
            "skipped": counts["skipped"],
            "xfailed": counts["xfailed"],
            "xpassed": counts["xpassed"],
            "total": len(nodes),
            "tamper": tamper,
            "suspicious": suspicious_tests,
            "failed_nodes": failed_nodes[:200],
            "collect_errors": test_res["collect_errors"][:20],
        }
        if tap_summary is not None:
            tests["source"] = "node-tap"
            tests["tap_summary"] = tap_summary
    else:
        # Non-pytest runners do not expose a portable per-test JSON stream. DoneProof
        # reports the real exit code and refuses to invent pass/fail counts.
        tests = {
            "mode": "exit-code",
            "counts_known": False,
            "passed": None,
            "failed": None,
            "skipped": None,
            "xfailed": None,
            "xpassed": None,
            "total": None,
            "tamper": tamper,
            "suspicious": suspicious_tests,
            "failed_nodes": [],
            "collect_errors": test_res["collect_errors"][:20],
        }
    stdout_norm = normalize_output(test_res["stdout"], root)
    command_entry = {
        "cmd": config["test_command"],
        "exit": test_res["exit_code"],
        "stdout_hash": sha256_text(stdout_norm),
        "duration_ms": test_res["duration_ms"],
        "replay": True,
        "coverage": bool(test_res.get("used_coverage")),
        "pytest_config": pytest_config_decision(root),
    }
    if offline:
        command_entry["offline"] = True
    if test_res["timed_out"]:
        command_entry["timed_out"] = True
    commands = [command_entry]

    if counts_known:
        baseline_ok = (
            not test_res["timed_out"] and test_res["exit_code"] == 0
            and counts["passed"] > 0 and counts["failed"] == 0 and counts["error"] == 0
        )
    else:
        baseline_ok = (
            not test_res["timed_out"] and test_res["exit_code"] == 0
            and not test_res["collect_errors"]
        )
    coverage = test_res.get("coverage")

    # Contract
    contract, contract_hash = load_contract(root, config)
    crit_results: list[dict[str, Any]] = []
    contract_manifest = None
    if contract is not None:
        crit_results = evaluate_criteria(contract, nodes)
        contract_manifest = {
            "path": contract_path(root, config).relative_to(root).as_posix(),
            "hash": contract_hash,
            "id": contract["id"],
            "criteria": crit_results,
        }

    # Claims
    claims: list[dict[str, Any]] = []
    if claim_enabled and message_text.strip():
        claims = audit_claims(message_text, {
            "command_executed": True,
            "command_exit": test_res["exit_code"] if not test_res["timed_out"] else 124,
            "tests": tests,
            "contract_present": contract is not None,
            "criteria": crit_results,
            "coverage": coverage,
        })

    # Oracle
    if quick:
        oracle = {
            "mode": config["oracle"].get("mode", "none"),
            "skipped": True,
            "agreement": None,
            "disagreements": [],
        }
    else:
        oracle = run_oracle(root, config, offline=offline)
        oracle["skipped"] = False

    # Stubs
    if not config["stub_hunter"].get("enabled", True):
        stubs: list[dict[str, Any]] = []
    else:
        stubs = scan_stubs(root, config, changed, exclude_files=oracle_excluded_files(config))

    # Mutation
    if quick:
        mutants = _empty_mutants("quick mode: mutation testing skipped")
    elif not baseline_ok:
        mutants = _empty_mutants("baseline tests did not pass; mutation testing skipped")
    else:
        mutants = run_mutation(
            root, config, changed, max_mutants=max_mutants, jobs=jobs,
            exclude_files=oracle_excluded_files(config), offline=offline,
        )

    fail_reasons: list[str] = []
    review_reasons: list[str] = []
    caveats: list[str] = []
    for item in tamper:
        fail_reasons.append(f"TAMPER: {item}")
    if test_res["timed_out"]:
        fail_reasons.append(f"test command timed out after {test_res['duration_ms']}ms")
    elif test_res["exit_code"] != 0:
        detail = ""
        if failed_nodes:
            detail = ": " + ", ".join(n["node"] for n in failed_nodes[:5])
        fail_reasons.append(f"test command exited {test_res['exit_code']}{detail}")
    elif counts_known and counts["passed"] == 0:
        fail_reasons.append("no tests passed (0 passed)")
    if test_res["collect_errors"]:
        fail_reasons.append(f"pytest collection errors: {len(test_res['collect_errors'])}")
    for crit in crit_results:
        if crit["status"] in {"UNCOVERED", "FAILED"}:
            fail_reasons.append(f"contract criterion {crit['id']} {crit['status']}: {crit['reason']}")
    for claim in claims:
        if not claim["supported"]:
            fail_reasons.append(f"UNSUPPORTED_CLAIM: \"{claim['text']}\" ({claim['reason']})")
    for disagreement in oracle.get("disagreements") or []:
        if oracle.get("mode") == "property":
            fail_reasons.append(
                f"oracle disagreement (property): {disagreement.get('test')} counterexample: {str(disagreement.get('input'))[:300]}"
            )
        else:
            inp = disagreement.get("input")
            fail_reasons.append(
                f"oracle disagreement (reference): input={json.dumps(inp, ensure_ascii=False)} a={disagreement.get('a')} b={disagreement.get('b')}"
            )
    if not mutants.get("skipped") and mutants.get("survived", 0) > 0:
        survivors = mutants.get("survivors") or []
        sample = ", ".join(f"{s['file']}:{s['line']} ({s['op']})" for s in survivors[:5])
        fail_reasons.append(
            f"{mutants['survived']} mutant(s) survived; MKR={mutants.get('mkr')}; {sample}"
        )
    if stubs:
        kinds = ", ".join(sorted({s["kind"] for s in stubs}))
        review_reasons.append(f"stub hunter flagged {len(stubs)} SUSPICIOUS pattern(s): {kinds}")
    unapproved_whitelist = mutants.get("unapproved_whitelist") or []
    if unapproved_whitelist:
        listed = ", ".join(f"{w['file']}:{w['line']} ({w['op']})" for w in unapproved_whitelist[:5])
        review_reasons.append(
            f"{len(unapproved_whitelist)} equivalent_whitelist entr(ies) lack a valid external approval: {listed}"
        )
    if suspicious_tests:
        review_reasons.append(f"test suite contains {len(suspicious_tests)} suspicious mock/monkeypatch pattern(s)")
    parse_errors = mutants.get("parse_errors") or []
    skipped_by_limit = int(mutants.get("skipped_by_limit") or 0)
    if not quick and not mutants.get("skipped") and parse_errors:
        listed = ", ".join(f"{e['file']} ({e['error']})" for e in parse_errors[:5])
        review_reasons.append(f"mutation could not parse {len(parse_errors)} production file(s): {listed}")
    if not quick and not mutants.get("skipped") and skipped_by_limit > 0:
        msg = (
            f"mutation testing stopped at max_mutants limit; {skipped_by_limit} candidate mutant(s) "
            "were not executed, so mutation evidence is partial"
        )
        if allow_partial_mutants:
            caveats.append(msg)
        else:
            review_reasons.append(msg)
    if not quick and baseline_ok and not mutants.get("skipped") and mutants.get("total", 0) == 0 and not parse_errors:
        review_reasons.append("no mutable statements were found; mutation evidence is empty")

    if fail_reasons:
        verdict = "FAIL"
        reasons = fail_reasons + review_reasons
    elif review_reasons:
        verdict = "REVIEW"
        reasons = review_reasons
    else:
        verdict = "PASS"
        reasons = []

    if tamper:
        tamper_check = {"status": "FAIL", "reason": f"{len(tamper)} monitored file(s) changed"}
    elif suspicious_tests:
        tamper_check = {"status": "REVIEW", "reason": f"{len(suspicious_tests)} suspicious test pattern(s)"}
    else:
        tamper_check = {"status": "PASS", "reason": "no monitored files changed"}
    if counts_known:
        tests_ok = tests.get("failed", 0) == 0 and tests.get("passed", 0) > 0 and not test_res["timed_out"] and not test_res["collect_errors"]
        tests_reason = f"{tests.get('passed', 0)} passed, {tests.get('failed', 0)} failed, {tests.get('skipped', 0)} skipped"
    else:
        tests_ok = not test_res["timed_out"] and test_res["exit_code"] == 0 and not test_res["collect_errors"]
        tests_reason = (
            f"test command exited {test_res['exit_code']}; per-test counts are unavailable for "
            f"language: {language} (verdict uses exit code + mutation testing)"
        )
    contract_bad = [c for c in crit_results if c.get("status") in {"UNCOVERED", "FAILED"}]
    if contract is None:
        contract_check = {"status": "NOT_APPLICABLE", "reason": "no contract file attached"}
    elif contract_bad:
        contract_check = {"status": "FAIL", "reason": "unmet criteria: " + ", ".join(c["id"] for c in contract_bad)}
    else:
        contract_check = {"status": "PASS", "reason": f"{len(crit_results)}/{len(crit_results)} criteria passed"}
    if oracle.get("mode") == "none":
        oracle_check = {"status": "UNKNOWN", "reason": "oracle.mode is none; semantic equivalence was not checked independently"}
    elif oracle.get("skipped"):
        oracle_check = {"status": "UNKNOWN", "reason": "oracle was not run in quick mode"}
    elif oracle.get("disagreements"):
        oracle_check = {"status": "FAIL", "reason": f"{len(oracle['disagreements'])} oracle disagreement(s)"}
    else:
        oracle_check = {"status": "PASS", "reason": f"{oracle.get('passed', 0)}/{oracle.get('tests', 0)} oracle checks agreed"}
    if mutants.get("skipped"):
        mutation_check = {"status": "UNKNOWN", "reason": mutants.get("skip_reason") or "mutation testing skipped"}
    elif mutants.get("survived", 0) > 0:
        mutation_check = {"status": "FAIL", "reason": f"{mutants['survived']} surviving mutant(s); MKR={mutants.get('mkr')}"}
    elif parse_errors:
        mutation_check = {"status": "UNKNOWN", "reason": f"{len(parse_errors)} production file(s) could not be parsed"}
    elif skipped_by_limit > 0:
        mutation_check = {
            "status": "PASS" if allow_partial_mutants else "REVIEW",
            "reason": (
                f"{mutants.get('killed', 0)}/{mutants.get('total', 0)} mutants killed; "
                f"{skipped_by_limit} candidate(s) not executed due to max_mutants limit"
            ),
        }
    else:
        mutation_check = {"status": "PASS", "reason": f"{mutants.get('killed', 0)}/{mutants.get('total', 0)} mutants killed"}
    if not config["stub_hunter"].get("enabled", True):
        stub_check = {"status": "NOT_APPLICABLE", "reason": "stub_hunter.enabled is false"}
    elif stubs:
        stub_check = {"status": "REVIEW", "reason": f"{len(stubs)} suspicious stub pattern(s)"}
    else:
        stub_check = {"status": "PASS", "reason": "no suspicious stubs"}
    if not claims:
        claims_check = {"status": "NOT_APPLICABLE", "reason": "no completion claim phrases were audited"}
    elif any(not c.get("supported") for c in claims):
        claims_check = {"status": "FAIL", "reason": "one or more audited claims are unsupported"}
    else:
        claims_check = {"status": "PASS", "reason": f"{len(claims)}/{len(claims)} audited claims supported"}
    checks = {
        "tamper": tamper_check,
        "tests": {"status": "PASS" if tests_ok else "FAIL", "reason": tests_reason},
        "contract": contract_check,
        "oracle": oracle_check,
        "mutation": mutation_check,
        "stubs": stub_check,
        "claims": claims_check,
    }
    unknowns = [
        {"check": name, "reason": info["reason"]}
        for name, info in checks.items() if info["status"] == "UNKNOWN"
    ]

    manifest_core: dict[str, Any] = {
        "schema": "doneproof/evidence@1",
        "run_id": run_id,
        "generated_at": now_iso(),
        "quick": bool(quick),
        "language": language,
        "repo": git_info(root),
        "env": env_info(),
        "integrity": {"baseline_hash": integrity["baseline_hash"]},
        "contract": contract_manifest,
        "commands": commands,
        "tests": tests,
        "coverage": coverage,
        "mutants": mutants,
        "oracle": oracle,
        "claims": claims,
        "stubs": stubs,
        "verdict": verdict,
        "reasons": reasons,
        "checks": checks,
        "unknowns": unknowns,
        "caveats": caveats,
    }
    if since_value:
        manifest_core["since"] = since_value

    artifacts: dict[str, bytes] = {
        "artifacts/test.stdout.txt": (test_res["stdout"] or "").encode("utf-8"),
        "artifacts/test.stderr.txt": (test_res["stderr"] or "").encode("utf-8"),
        "artifacts/config.yaml": config_path(root).read_bytes(),
    }
    cpath = contract_path(root, config)
    if cpath.exists():
        artifacts["artifacts/contract.yaml"] = cpath.read_bytes()
    if coverage is not None:
        artifacts["artifacts/coverage.json"] = (dump_json(coverage) + "\n").encode("utf-8")

    manifest, bundle_path = build_bundle(run_dir, manifest_core, artifacts, root, config)
    (run_dir / "report.html").write_text(render_html(manifest), encoding="utf-8", newline="\n")
    (run_dir / "report.sarif").write_text(dump_json(render_sarif(manifest)) + "\n", encoding="utf-8", newline="\n")
    return CheckResult(manifest, run_dir=run_dir, bundle_path=bundle_path)


def public_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    return dict(manifest)


def latest_run_dir(root: Path) -> Path | None:
    base = runs_dir(Path(root).resolve())
    if not base.is_dir():
        return None
    candidates = [p for p in base.iterdir() if p.is_dir() and (p / "manifest.json").is_file()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.name)
