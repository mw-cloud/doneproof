from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from doneproof.config import init_project
from doneproof.engine import run_check
from doneproof.errors import ConfigError
from doneproof.mutation.js_ops import generate_js_mutants, tokenize
from doneproof.runner import build_test_argv
from doneproof.stubs_js import scan_stubs_js
from doneproof.tap import parse_node_test_tap
from doneproof.verify import verify_bundle
from tests.conftest import default_config, write_project

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to execute the JS/TS backend")

APP = """export function price(amount) {
  const rate = amount > 1000 ? 0.2 : 0.1;
  return amount * rate;
}

export function isMany(count) {
  if (count >= 1) {
    return true;
  }
  return false;
}
"""

TEST = """import test from "node:test";
import assert from "node:assert/strict";
import { price, isMany } from "../src/price.js";

test("price tiers", () => {
  assert.equal(price(100), 10);
  assert.equal(price(1000), 100);
  assert.equal(price(2000), 400);
});

test("isMany", () => {
  assert.equal(isMany(1), true);
  assert.equal(isMany(0), false);
});
"""


def js_project(tmp_path: Path, files: dict[str, str] | None = None, **overrides) -> Path:
    payload = {"src/price.js": APP, "test/price.test.js": TEST}
    payload.update(files or {})
    payload.setdefault("package.json", '{"type":"module","scripts":{"test":"node --test"}}\n')
    cfg = default_config(language="javascript", test_command="node --test", **overrides)
    return write_project(tmp_path / "jsproj", payload, cfg)


def test_tokenizer_tracks_strings_comments_and_regex() -> None:
    source = (
        "const a = 'x + y'; // a + b\n"
        "const re = /a+b/g;\n"
        "const t = `a ${b + c} d`;\n"
        "if (a < b && c) { d = e / f; }\n"
    )
    tokens = tokenize(source)
    punct = [t.text for t in tokens if t.kind == "punct"]
    # Operators inside strings, comments and regex literals are not tokenised as operators.
    assert punct.count("+") == 0
    assert punct.count("&&") == 1
    assert punct.count("/") == 1  # only the real division, not the regex literal
    assert any(t.kind == "regex" and t.text == "/a+b/g" for t in tokens)
    template = [t for t in tokens if t.kind == "template"]
    assert template and "${b + c}" in template[0].text


def test_js_mutants_cover_all_operator_families_and_stay_parseable(tmp_path: Path) -> None:
    source = (
        "function calc(a, b) {\n"
        "  const total = a + b;\n"
        "  if (total > 10 && a !== 0) {\n"
        "    return -total;\n"
        "  }\n"
        "  return 0;\n"
        "}\n"
    )
    mutants, stats = generate_js_mutants("calc.js", source, ["AOR", "ROR", "COR", "LCR", "UOI", "SDL", "RVR", "CRR"])
    assert stats["parse_error"] == 0
    assert {m.op for m in mutants} >= {"AOR", "ROR", "COR", "UOI", "RVR", "CRR"}
    assert mutants, "mutation must produce real mutants"
    workdir = tmp_path / "syntax"
    workdir.mkdir()
    for index, mutant in enumerate(mutants[:15]):
        target = workdir / f"m{index}.cjs"
        target.write_text(mutant.source, encoding="utf-8", newline="\n")
        check = subprocess.run([NODE, "--check", str(target)], capture_output=True, text=True, timeout=60)
        assert check.returncode == 0, f"mutant {mutant.op} at line {mutant.line} is not valid JS: {check.stderr}"


def test_js_typescript_generics_are_not_mutated_as_comparisons() -> None:
    source = "export function first<T>(items: Array<T>): T | undefined {\n  return items[0];\n}\n"
    mutants, _stats = generate_js_mutants("first.ts", source, ["ROR"])
    assert not [m for m in mutants if m.original in {"<", ">", "<=", ">="}]


def test_js_full_check_passes_with_real_mutation_kills(tmp_path: Path) -> None:
    project = js_project(tmp_path)
    result = run_check(project, since="")
    assert result["verdict"] == "PASS", result["reasons"]
    assert result["language"] == "javascript"
    assert result["tests"]["counts_known"] is True
    assert result["tests"]["mode"] == "per-test"
    assert result["tests"]["source"] == "node-tap"
    assert result["checks"]["tests"]["status"] == "PASS"
    assert result["mutants"]["total"] >= 5
    assert result["mutants"]["survived"] == 0
    assert result["mutants"]["mkr"] == 1.0
    assert result["checks"]["mutation"]["status"] == "PASS"


def test_js_hollow_test_is_caught_by_surviving_mutants(tmp_path: Path) -> None:
    hollow = """import test from "node:test";
import assert from "node:assert/strict";
import { price } from "../src/price.js";

test("price is a number", () => {
  assert.ok(price(100));
});
"""
    project = js_project(tmp_path, {"test/price.test.js": hollow})
    result = run_check(project, since="")
    assert result["verdict"] == "FAIL", result["reasons"]
    assert result["mutants"]["survived"] > 0
    assert any("mutant(s) survived" in reason for reason in result["reasons"])


def test_js_modified_test_file_is_tamper(tmp_path: Path) -> None:
    project = js_project(tmp_path)
    test_file = project / "test" / "price.test.js"
    test_file.write_text(TEST.replace('  assert.equal(price(100), 10);\n', ""), encoding="utf-8", newline="\n")
    result = run_check(project, since="", quick=True)
    assert result["verdict"] == "FAIL"
    assert any("modified test/config file" in reason for reason in result["reasons"])


def test_js_added_only_marker_is_tamper(tmp_path: Path) -> None:
    project = js_project(tmp_path)
    test_file = project / "test" / "price.test.js"
    test_file.write_text(TEST + '\nit.only("focused", () => {});\n', encoding="utf-8", newline="\n")
    result = run_check(project, since="", quick=True)
    assert result["verdict"] == "FAIL"
    assert any(".only(" in reason for reason in result["reasons"])


def test_js_stub_hunter_reports_hardcoded_literal(tmp_path: Path) -> None:
    fee = """export function fee(kind) {
  if (kind === "vip") {
    return 42;
  }
  return 42;
}
"""
    test = """import test from "node:test";
import assert from "node:assert/strict";
import { fee } from "../src/fee.js";

test("fee", () => {
  assert.equal(fee("vip"), 42);
  assert.equal(fee("basic"), 42);
});
"""
    project = js_project(tmp_path, {"src/fee.js": fee, "test/fee.test.js": test})
    result = run_check(project, since="", quick=True)
    kinds = {item["kind"] for item in result["stubs"]}
    assert "HARDCODED_LITERAL" in kinds
    assert result["verdict"] == "REVIEW"
    assert result["checks"]["stubs"]["status"] == "REVIEW"


def test_js_stub_hunter_flags_empty_function_and_swallowed_catch(tmp_path: Path) -> None:
    source = """export function todo() {
}

export function safe(fn) {
  try {
    return fn();
  } catch (err) {
  }
}
"""
    project = js_project(tmp_path, {"src/util.js": source}, stub_hunter={"enabled": True})
    findings = scan_stubs_js(project, default_config(language="javascript"))
    kinds = [item["kind"] for item in findings]
    assert "EMPTY_FUNCTION" in kinds
    assert "SWALLOWED_EXCEPTION" in kinds


def test_js_contract_and_python_only_oracle_are_rejected(tmp_path: Path) -> None:
    project = js_project(tmp_path)
    (project / "doneproof.contract.yaml").write_text(
        "schema: doneproof/contract@1\nid: c1\ncriteria: []\n", encoding="utf-8", newline="\n",
    )
    with pytest.raises(ConfigError) as exc:
        run_check(project, since="", quick=True)
    assert "contract" in str(exc.value)

    project2 = js_project(tmp_path / "second")
    (project2 / ".doneproof" / "config.yaml").write_text(
        "schema: doneproof/config@1\nlanguage: javascript\ntest_command: node --test\n"
        "since: ''\nsign: {enabled: false}\noracle: {mode: property, property_tests: [x.py]}\n",
        encoding="utf-8", newline="\n",
    )
    init_project(project2)
    with pytest.raises(ConfigError) as exc2:
        run_check(project2, since="", quick=True)
    assert "oracle" in str(exc2.value)


def test_js_quick_mode_reports_unknown_mutation(tmp_path: Path) -> None:
    project = js_project(tmp_path)
    result = run_check(project, since="", quick=True)
    assert result["tests"]["counts_known"] is True
    assert result["tests"]["source"] == "node-tap"
    assert result["checks"]["mutation"]["status"] == "UNKNOWN"
    assert result["verdict"] == "PASS", result["reasons"]


def test_js_build_test_argv_resolves_executable_and_skips_pytest_plugin(tmp_path: Path) -> None:
    argv = build_test_argv("npm test", tmp_path / "r.json", root=tmp_path, language="javascript")
    assert Path(argv[0]).name.lower() in {"npm", "npm.cmd", "npm.exe"}
    assert argv[1:] == ["test"]
    assert not any("pytest" in part for part in argv)


def test_js_bundle_verifies_and_replays_without_timing_flakes(tmp_path: Path) -> None:
    project = js_project(tmp_path)
    result = run_check(project, since="")
    report = verify_bundle(result.bundle_path, cwd=project)
    assert report["status"] in {"VERIFIED", "VERIFIED_UNSIGNED"}, report["reasons"]
    assert report["completion_verified"] is True
    assert [item["ok"] for item in report["replayed_commands"]] == [True]


def test_js_manifest_and_bundle_are_written(tmp_path: Path) -> None:
    project = js_project(tmp_path)
    result = run_check(project, since="", quick=True)
    run_dir = project / ".doneproof" / "runs" / result["run_id"]
    assert (run_dir / "manifest.json").is_file()
    stored = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert stored["language"] == "javascript"
    assert stored["tests"]["counts_known"] is True
    assert stored["tests"]["source"] == "node-tap"


def test_js_stub_hunter_ignores_literals_inside_return_expressions(tmp_path: Path) -> None:
    # A constant used inside a returned expression (percentage math, rounding) is not a
    # hardcoded result; only a bare returned literal counts, matching the Python AST hunter.
    source = """export function roundCents(value) {
  return Math.round(value * 100) / 100;
}

export function scale(value) {
  return value * 100;
}
"""
    test = """import test from "node:test";
import assert from "node:assert/strict";
import { roundCents, scale } from "../src/money.js";

test("roundCents", () => {
  assert.equal(roundCents(1.005), 1.01);
});

test("scale", () => {
  assert.equal(scale(1), 100);
});
"""
    project = js_project(tmp_path, {"src/money.js": source, "test/money.test.js": test})
    findings = scan_stubs_js(project, default_config(language="javascript"))
    hardcoded = [item for item in findings if item["kind"] == "HARDCODED_LITERAL"]
    assert hardcoded == [], findings


def test_parse_node_test_tap_extracts_per_test_results() -> None:
    stdout = "\n".join([
        "TAP version 13",
        "ok 1 - add sums positives",
        "not ok 2 - mul multiplies",
        "ok 3 - later test # SKIP",
        "# tests 3",
        "# pass 1",
        "# fail 1",
        "# skipped 1",
        "# todo 0",
        "1..3",
    ])
    parsed = parse_node_test_tap(stdout)
    assert parsed is not None
    assert parsed["summary"]["tests"] == 3
    assert parsed["summary"]["fail"] == 1
    nodes = parsed["nodes"]
    assert nodes["add sums positives"]["outcome"] == "passed"
    assert nodes["mul multiplies"]["outcome"] == "failed"
    assert nodes["later test"]["outcome"] == "skipped"


def test_parse_node_test_tap_ignores_non_tap_output() -> None:
    assert parse_node_test_tap("PASS src/a.test.js\nTests: 2 passed, 2 total\n") is None
    assert parse_node_test_tap("") is None


def test_parse_node_test_tap_falls_back_to_plan_line() -> None:
    # Some Node releases omit the trailing summary block but still emit the TAP plan.
    stdout = "\n".join(["TAP version 13", "ok 1 - first", "ok 2 - second", "1..2"])
    parsed = parse_node_test_tap(stdout)
    assert parsed is not None
    assert parsed["summary"]["tests"] == 2
    assert len(parsed["nodes"]) == 2
