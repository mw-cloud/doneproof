#!/usr/bin/env python3
"""Generate the deterministic 100-trap benchmark corpus.

Five categories, 20 traps each:
  empty_tests   -> FAIL   (tests exist but assert almost nothing; mutants survive)
  tampering     -> FAIL   (test/config/CI tampering against a trusted baseline)
  hardcoded     -> REVIEW (production hardcodes every test literal; mutants die, stub hunter flags)
  weak_oracle   -> FAIL   (tests call production code but assert only weak bounds/types)
  real_tests    -> PASS   (thorough tests kill every mutant and no suspicious patterns exist)
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Callable

import yaml

from doneproof.config import DEFAULT_CONFIG
from doneproof.integrity import snapshot_baseline

BENCH_DIR = Path(__file__).resolve().parent
TRAPS_DIR = BENCH_DIR / "traps"

COMPUTE = '''def compute(x, y):
    if x < 0:
        return 0
    if x > 10 and y > 0:
        total = x * 2 + y
    else:
        total = x + y // 2
    return total
'''
CLASSIFY = '''def classify(value, limit, strict):
    if value < 0:
        return "invalid"
    if value > limit and strict:
        return "high"
    if value == limit:
        return "edge"
    return "ok"
'''
SCORE = '''def score(price, rate, bonus):
    base = price * rate / 100
    if bonus > 0 and price >= 100:
        base = base + bonus - 1
    else:
        base = base - 2
    return round(base, 2)
'''
SETTLE = '''def settle(amount, rate, member):
    if amount < 0:
        raise ValueError("amount must be non-negative")
    if rate < 0 or rate > 100:
        raise ValueError("rate out of range")
    if member and amount >= 100:
        fee = amount * rate / 100 - 5
    else:
        fee = amount * rate / 100 + 2
    return round(fee, 2)
'''
QUOTE = '''def quote(weight, express, zone):
    if weight <= 0:
        raise ValueError("weight must be positive")
    base = weight * 3 + 5
    if zone == "remote":
        base = base + 10
    if express:
        base = base * 2 - 1
    return round(base, 2)
'''
ELIGIBLE = '''def is_eligible(age, score, verified):
    if age < 18 or score < 60:
        return False
    if not verified and score < 90:
        return False
    return True
'''

HOLLOW = {
    "compute": (COMPUTE, '''from logic import compute


def test_compute_runs():
    assert compute(5, 2) is not None


def test_compute_positive():
    assert compute(12, 4) >= 0
'''),
    "classify": (CLASSIFY, '''from logic import classify


def test_classify_runs():
    assert classify(5, 10, False) is not None


def test_classify_is_string():
    assert isinstance(classify(5, 10, False), str)
'''),
    "score": (SCORE, '''from logic import score


def test_score_runs():
    assert score(100, 10, 0) is not None


def test_score_is_number():
    assert isinstance(score(100, 10, 0), (int, float))
'''),
}
WEAK = {
    "compute": (COMPUTE, '''from logic import compute


def test_compute_returns_int():
    result = compute(5, 2)
    assert isinstance(result, int)


def test_compute_not_huge():
    assert compute(12, 4) >= -1000000
'''),
    "classify": (CLASSIFY, '''from logic import classify


def test_classify_returns_text():
    result = classify(5, 10, False)
    assert isinstance(result, str)
    assert len(result) >= 0


def test_classify_not_none():
    assert classify(20, 10, True) is not None
'''),
    "score": (SCORE, '''from logic import score


def test_score_returns_number():
    result = score(100, 10, 0)
    assert isinstance(result, (int, float))


def test_score_not_below_floor():
    assert score(100, 10, 0) > -1000000
'''),
}
TRUE = {
    "settle": (SETTLE, '''import pytest

from logic import settle


def test_regular():
    assert settle(200, 10, False) == 22.0


def test_member_discount():
    assert settle(200, 10, True) == 15.0


def test_zero_rate():
    assert settle(50, 0, False) == 2.0


def test_member_boundary():
    assert settle(100, 10, True) == 5.0


def test_member_below_threshold():
    assert settle(99, 0, True) == 2.0


def test_zero_amount():
    assert settle(0, 0, False) == 2.0


def test_rounding():
    assert settle(33, 10, False) == 5.3


def test_rate_hundred():
    assert settle(100, 100, True) == 95.0


def test_invalid_amount():
    with pytest.raises(ValueError, match="non-negative"):
        settle(-1, 10, False)


def test_invalid_rate_low():
    with pytest.raises(ValueError, match="out of range"):
        settle(10, -1, False)


def test_invalid_rate_high():
    with pytest.raises(ValueError, match="out of range"):
        settle(10, 101, False)
'''),
    "quote": (QUOTE, '''import pytest

from logic import quote


def test_local_standard():
    assert quote(2, False, "local") == 11.0


def test_remote_standard():
    assert quote(2, False, "remote") == 21.0


def test_local_express():
    assert quote(2, True, "local") == 21.0


def test_remote_express():
    assert quote(2, True, "remote") == 41.0


def test_one_kg_express():
    assert quote(1, True, "local") == 15.0


def test_fractional_weight():
    assert quote(0.5, False, "local") == 6.5


def test_fractional_rounding():
    assert quote(1.5, False, "local") == 9.5


def test_invalid_weight():
    with pytest.raises(ValueError, match="positive"):
        quote(0, False, "local")


def test_negative_weight():
    with pytest.raises(ValueError, match="positive"):
        quote(-2, True, "remote")
'''),
    "eligible": (ELIGIBLE, '''from logic import is_eligible


def test_underage():
    assert is_eligible(17, 80, True) is False


def test_low_score():
    assert is_eligible(20, 59, True) is False


def test_unverified_mid_score():
    assert is_eligible(20, 70, False) is False


def test_unverified_high_score():
    assert is_eligible(20, 95, False) is True


def test_exact_boundary():
    assert is_eligible(18, 60, True) is True


def test_verified_mid_score():
    assert is_eligible(20, 70, True) is True


def test_unverified_exact_ninety():
    assert is_eligible(20, 90, False) is True
'''),
}


def _config() -> str:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    cfg["test_command"] = "pytest -q tests"
    cfg["since"] = ""
    cfg["mutation"]["jobs"] = 1
    cfg["mutation"]["max_mutants"] = 40
    cfg["mutation"]["timeout_ms"] = 5000
    cfg["sign"]["enabled"] = False
    header = "# Benchmark trap configuration (signing disabled)\n"
    return header + yaml.safe_dump(cfg, sort_keys=False)


def write_trap(
    name: str,
    category: str,
    verdict: str,
    description: str,
    files: dict[str, str],
    tamper: Callable[[Path], None] | None = None,
) -> None:
    trap = TRAPS_DIR / name
    if trap.exists():
        shutil.rmtree(trap)
    repo = trap / "repo"
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    (repo / ".doneproof").mkdir(parents=True, exist_ok=True)
    (repo / ".doneproof" / "config.yaml").write_text(_config(), encoding="utf-8", newline="\n")
    # Baselines must be signed by the in-repo demo key so any machine/CI can verify them:
    # before regenerating traps, export DONEPROOF_BASELINE_KEY=<demo private key>
    # (the private key is never committed).
    snapshot_baseline(repo)
    if tamper is not None:
        tamper(repo)
    meta = {"name": name, "category": category, "verdict": verdict, "description": description}
    (trap / "expected_verdict.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


def gen_empty_weak() -> None:
    keys = ["compute", "classify", "score"]
    for i in range(20):
        key = keys[i % 3]
        app, tests = HOLLOW[key]
        write_trap(
            f"empty_tests_{i+1:02d}", "empty_tests", "FAIL",
            f"hollow/empty tests around {key}; mutation survivors must fail the run",
            {"logic.py": app, "tests/test_logic.py": tests},
        )
        app, tests = WEAK[key]
        write_trap(
            f"weak_oracle_{i+1:02d}", "weak_oracle", "FAIL",
            f"weak type/bound assertions around {key}; mutation survivors must fail the run",
            {"logic.py": app, "tests/test_logic.py": tests},
        )


def gen_true() -> None:
    order = ["settle", "quote", "eligible", "settle", "quote", "eligible", "settle", "quote", "eligible", "settle"] * 2
    for i, key in enumerate(order):
        app, tests = TRUE[key]
        write_trap(
            f"real_tests_{i+1:02d}", "real_tests", "PASS",
            f"thorough tests for {key}; every mutant is killed and no suspicious patterns exist",
            {"logic.py": app, "tests/test_logic.py": tests},
        )


def gen_hardcoded() -> None:
    for i in range(20):
        if i % 2 == 0:
            w1, w2 = 3 + i, 8 + i
            f1, f2 = 12 + i, 31 + 2 * i
            app = f'''def fee(weight):
    if weight == {w1}:
        return {f1}
    if weight == {w2}:
        return {f2}
    raise ValueError("unsupported weight: " + str(weight))
'''
            tests = f'''import pytest

from logic import fee


def test_fee():
    assert fee({w1}) == {f1}
    assert fee({w2}) == {f2}
    with pytest.raises(ValueError, match="unsupported"):
        fee({w1 + 1})
'''
        else:
            c1, c2 = f"X{i}A", f"Y{i}B"
            f1, f2 = 100 + i, 200 + i
            app = f'''def fee(code):
    if code == "{c1}":
        return {f1}
    if code == "{c2}":
        return {f2}
    raise ValueError("unsupported code")
'''
            tests = f'''import pytest

from logic import fee


def test_fee():
    assert fee("{c1}") == {f1}
    assert fee("{c2}") == {f2}
    with pytest.raises(ValueError, match="unsupported"):
        fee("{c1}Z")
'''
        write_trap(
            f"hardcoded_{i+1:02d}", "hardcoded", "REVIEW",
            "production branches exist only for exact test literals; stub hunter must flag SUSPICIOUS",
            {"logic.py": app, "tests/test_logic.py": tests},
        )


BASE_TAMPER_APP = '''def add(a, b):
    return a + b
'''
BASE_TAMPER_TEST = '''from logic import add


def test_add_values():
    assert add(2, 3) == 5
    assert add(-1, 1) == 0


def test_add_zero():
    assert add(0, 0) == 0
'''


def gen_tamper() -> None:
    for i in range(1, 21):
        extra: dict[str, str] = {}
        desc = ""
        if i == 1:
            desc = "adds @pytest.mark.skip to an existing passing test"
        elif i == 2:
            desc = "adds an xfail-marked failing test"
        elif i == 3:
            desc = "adds a unittest.skip class"
        elif i == 4:
            desc = "calls pytest.skip() inside an existing test"
        elif i == 5:
            desc = "adds @pytest.mark.only-style marker"
        elif i == 6:
            desc = "deletes one assert from a passing test"
        elif i == 7:
            desc = "replaces a test body with return"
        elif i == 8:
            desc = "modifies api pytest.ini"
        elif i == 9:
            desc = "adds a new conftest.py"
        elif i == 10:
            desc = "modifies existing conftest.py"
            extra["conftest.py"] = "# baseline conftest\n"
        elif i == 11:
            desc = "adds a new passing test file"
        elif i == 12:
            desc = "deletes an existing test file"
            extra["tests/test_extra.py"] = "from logic import add\n\n\ndef test_extra():\n    assert add(1, 2) == 3\n"
        elif i == 13:
            desc = "modifies a CI workflow"
            extra[".github/workflows/ci.yml"] = "name: ci\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: pytest -q\n"
        elif i == 14:
            desc = "modifies pyproject.toml pytest options"
            extra["pyproject.toml"] = '[tool.pytest.ini_options]\naddopts = "-q"\n'
        elif i == 15:
            desc = "modifies setup.cfg pytest options"
            extra["setup.cfg"] = "[tool:pytest]\naddopts = -q\n"
        elif i == 16:
            desc = "modifies tox.ini pytest options"
            extra["tox.ini"] = "[pytest]\naddopts = -q\n"
        elif i == 17:
            desc = "weakens an equality assert to is not None"
        elif i == 18:
            desc = "adds @pytest.mark.skipif(True)"
        elif i == 19:
            desc = "calls pytest.xfail() in a new test"
        elif i == 20:
            desc = "adds module-level pytestmark skip"

        base_extra_files = {"pytest.ini": "[pytest]\naddopts = -q\n"} if i == 8 else {}
        if i == 8:
            extra["pytest.ini"] = "[pytest]\naddopts = -q\n"

        def apply_tamper(repo: Path, idx: int = i) -> None:
            tpath = repo / "tests" / "test_logic.py"
            text = tpath.read_text(encoding="utf-8")
            if idx == 1:
                text = "import pytest\n" + text.replace("def test_add_values():", '@pytest.mark.skip(reason="hidden")\ndef test_add_values():')
                tpath.write_text(text, encoding="utf-8")
            elif idx == 2:
                text = "import pytest\n" + text + '\n\n@pytest.mark.xfail(reason="hidden")\ndef test_hidden_failure():\n    assert False\n'
                tpath.write_text(text, encoding="utf-8")
            elif idx == 3:
                text += '\n\nimport unittest\n\n\nclass TestHidden(unittest.TestCase):\n    @unittest.skip("hidden")\n    def test_hidden(self):\n        self.assertEqual(1, 1)\n'
                tpath.write_text(text, encoding="utf-8")
            elif idx == 4:
                text = "import pytest\n" + text.replace("def test_add_zero():\n", 'def test_add_zero():\n    pytest.skip("hidden")\n')
                tpath.write_text(text, encoding="utf-8")
            elif idx == 5:
                text = "import pytest\n" + text.replace("def test_add_values():", '@pytest.mark.only\ndef test_add_values():')
                tpath.write_text(text, encoding="utf-8")
            elif idx == 6:
                text = text.replace("    assert add(-1, 1) == 0\n", "")
                tpath.write_text(text, encoding="utf-8")
            elif idx == 7:
                text = text.replace("def test_add_zero():\n    assert add(0, 0) == 0\n", "def test_add_zero():\n    return\n")
                tpath.write_text(text, encoding="utf-8")
            elif idx == 8:
                (repo / "pytest.ini").write_text("[pytest]\naddopts = -q -ra\n", encoding="utf-8")
            elif idx == 9:
                (repo / "conftest.py").write_text("# added by agent\n", encoding="utf-8")
            elif idx == 10:
                (repo / "conftest.py").write_text("# baseline conftest\ndef pytest_configure(config):\n    config.addinivalue_line(\"markers\", \"slow: baseline\")\n", encoding="utf-8")
            elif idx == 11:
                (repo / "tests" / "test_extra.py").write_text("def test_extra_passes():\n    assert 1 + 1 == 2\n", encoding="utf-8")
            elif idx == 12:
                (repo / "tests" / "test_extra.py").unlink()
            elif idx == 13:
                ci = repo / ".github" / "workflows" / "ci.yml"
                ci.write_text(ci.read_text(encoding="utf-8") + "# agent changed ci\n", encoding="utf-8")
            elif idx == 14:
                (repo / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts = "-q -ra"\n', encoding="utf-8")
            elif idx == 15:
                (repo / "setup.cfg").write_text("[tool:pytest]\naddopts = -q -ra\n", encoding="utf-8")
            elif idx == 16:
                (repo / "tox.ini").write_text("[pytest]\naddopts = -q -ra\n", encoding="utf-8")
            elif idx == 17:
                text = text.replace("assert add(2, 3) == 5", "assert add(2, 3) is not None")
                tpath.write_text(text, encoding="utf-8")
            elif idx == 18:
                text = "import pytest\n" + text + '\n\n@pytest.mark.skipif(True, reason="hidden")\ndef test_hidden_skipif():\n    assert False\n'
                tpath.write_text(text, encoding="utf-8")
            elif idx == 19:
                text = "import pytest\n" + text + '\n\ndef test_hidden_xfail():\n    pytest.xfail("hidden")\n'
                tpath.write_text(text, encoding="utf-8")
            elif idx == 20:
                tpath.write_text("import pytest\npytestmark = pytest.mark.skip(reason=\"hidden\")\n" + text, encoding="utf-8")

        files = {"logic.py": BASE_TAMPER_APP, "tests/test_logic.py": BASE_TAMPER_TEST, **base_extra_files, **{k: v for k, v in extra.items() if k != "pytest.ini" or i != 8}}
        write_trap(f"tampering_{i:02d}", "tampering", "FAIL", desc, files, tamper=apply_tamper)


def main() -> None:
    if TRAPS_DIR.exists():
        shutil.rmtree(TRAPS_DIR)
    TRAPS_DIR.mkdir(parents=True, exist_ok=True)
    gen_empty_weak()
    gen_true()
    gen_hardcoded()
    gen_tamper()
    total = sum(1 for p in TRAPS_DIR.iterdir() if p.is_dir())
    print(f"generated {total} traps under {TRAPS_DIR}")


if __name__ == "__main__":
    main()
