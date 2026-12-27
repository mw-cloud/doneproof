from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import default_config
from doneproof.errors import ConfigError
from doneproof.oracle import (
    _shrink_candidates,
    _values_equal,
    extract_counterexample,
    oracle_excluded_files,
    run_oracle,
    run_property_oracle,
    run_reference_oracle,
    validate_oracle_config,
)


def _cfg(mode: str, **extra):
    cfg = default_config()
    cfg["oracle"] = {"mode": mode, "reference": None, "property_tests": [], **extra}
    return cfg


def _ref_fixture(tmp_path: Path, target: str, reference: str, inputs: str, tolerance: float = 0.0):
    (tmp_path / "target.py").write_text(target, encoding="utf-8")
    (tmp_path / "ref.py").write_text(reference, encoding="utf-8")
    (tmp_path / "cases.jsonl").write_text(inputs, encoding="utf-8")
    return _cfg("reference", target="target.py:f", reference="ref.py:f", inputs="cases.jsonl", tolerance=tolerance)


def test_reference_agreement_with_file_callables_and_jsonl(tmp_path: Path):
    cfg = _ref_fixture(
        tmp_path,
        "def f(x):\n    return x * 2\n",
        "def f(x):\n    return x + x\n",
        '{"args": [3], "kwargs": {}}\n{"args": [0]}\n[4]\n5\n',
    )
    validate_oracle_config(tmp_path, cfg)
    res = run_oracle(tmp_path, cfg)
    assert res["mode"] == "reference" and res["cases"] == 4
    assert res["agreement"] == 1.0 and res["disagreements"] == []
    assert oracle_excluded_files(cfg) == {"ref.py"}


def test_reference_disagreement_shrinks_to_minimal_counterexample(tmp_path: Path):
    cfg = _ref_fixture(
        tmp_path,
        "def f(x):\n    return x * x if x < 10 else 0\n",
        "def f(x):\n    return x * x\n",
        '{"args": [100], "kwargs": {}}\n',
    )
    res = run_reference_oracle(tmp_path, cfg["oracle"])
    assert res["agreement"] == 0.0 and len(res["disagreements"]) == 1
    d = res["disagreements"][0]
    assert d["input"] == {"args": [10], "kwargs": {}}
    assert d["original_input"]["args"] == [100]
    assert d["a"] == "0" and d["b"] == "100"
    assert d["minimal"] is True


def test_reference_tolerance_and_float_shrink(tmp_path: Path):
    inputs = '{"args": [1.0]}\n'
    cfg = _ref_fixture(tmp_path, "def f(x):\n    return x + 0.05\n", "def f(x):\n    return x\n", inputs, tolerance=0.1)
    assert run_reference_oracle(tmp_path, cfg["oracle"])["agreement"] == 1.0
    cfg["oracle"]["tolerance"] = 0.0
    res = run_reference_oracle(tmp_path, cfg["oracle"])
    assert res["agreement"] == 0.0
    assert res["disagreements"][0]["input"]["args"] == [0.0]


def test_reference_exception_agreement_rules(tmp_path: Path):
    same = _ref_fixture(
        tmp_path,
        "def f(x):\n    raise ValueError('a')\n",
        "def f(x):\n    raise ValueError('b')\n",
        '{"args": [1]}\n',
    )
    assert run_reference_oracle(tmp_path, same["oracle"])["agreement"] == 1.0
    diff_type = _ref_fixture(
        tmp_path,
        "def f(x):\n    raise ValueError('a')\n",
        "def f(x):\n    raise TypeError('a')\n",
        '{"args": [1]}\n',
    )
    assert run_reference_oracle(tmp_path, diff_type["oracle"])["agreement"] == 0.0
    exc_vs_ok = _ref_fixture(
        tmp_path,
        "def f(x):\n    raise ValueError('a')\n",
        "def f(x):\n    return 1\n",
        '{"args": [1]}\n',
    )
    res = run_reference_oracle(tmp_path, exc_vs_ok["oracle"])
    assert res["agreement"] == 0.0 and "ValueError" in res["disagreements"][0]["a"]


def test_reference_module_spec_and_json_array_inputs(tmp_path: Path):
    (tmp_path / "pkg.py").write_text("def f(a, b=1):\n    return a + b\n", encoding="utf-8")
    (tmp_path / "ref.py").write_text("def g(a, b=1):\n    return a + b\n", encoding="utf-8")
    (tmp_path / "cases.json").write_text(json.dumps([{"args": [1], "kwargs": {"b": 2}}, {"args": [5, 5]}]), encoding="utf-8")
    cfg = _cfg("reference", target="pkg:f", reference="ref.py:g", inputs="cases.json")
    res = run_reference_oracle(tmp_path, cfg["oracle"])
    assert res["agreement"] == 1.0 and res["cases"] == 2
    assert "pkg" not in __import__("sys").modules


def test_reference_nested_values_and_shrink_helpers():
    assert _values_equal([1, {"a": 2.0}], [1, {"a": 2.04}], 0.1)
    assert not _values_equal([1], [1, 2], 0.0)
    assert not _values_equal(True, 1, 0.0)
    assert _values_equal(float("nan"), float("nan"), 0.0)
    assert _values_equal(float("inf"), float("inf"), 0.0)
    cands = _shrink_candidates(100)
    assert 0 in cands and 50 in cands and 99 in cands
    assert 0 in _shrink_candidates(-3)
    assert 0.0 in _shrink_candidates(2.5)
    assert "" in _shrink_candidates("abc")
    assert [] in _shrink_candidates([1, 2])
    assert {} in _shrink_candidates({"a": 1})


def test_reference_config_validation_errors(tmp_path: Path):
    cfg = _cfg("reference", target="target.py:f", reference="ref.py:f", inputs="missing.jsonl")
    with pytest.raises(ConfigError):
        validate_oracle_config(tmp_path, cfg)
    cfg = _cfg("reference", target="bad", reference="ref.py:f", inputs="cases.jsonl")
    with pytest.raises(ConfigError):
        validate_oracle_config(tmp_path, cfg)
    (tmp_path / "cases.jsonl").write_text("", encoding="utf-8")
    cfg = _cfg("reference", target="target.py:f", reference="ref.py:f", inputs="cases.jsonl", tolerance=-1)
    with pytest.raises(ConfigError):
        validate_oracle_config(tmp_path, cfg)
    cfg = _cfg("property")
    with pytest.raises(ConfigError):
        validate_oracle_config(tmp_path, cfg)
    cfg = _cfg("property", property_tests=["missing.py"])
    with pytest.raises(ConfigError):
        validate_oracle_config(tmp_path, cfg)
    assert oracle_excluded_files(_cfg("none")) == set()


def test_reference_missing_files_and_callable_errors(tmp_path: Path):
    (tmp_path / "target.py").write_text("def f(x):\n    return x\n", encoding="utf-8")
    (tmp_path / "ref.py").write_text("def f(x):\n    return x\n", encoding="utf-8")
    (tmp_path / "cases.jsonl").write_text("not json\n", encoding="utf-8")
    cfg = _cfg("reference", target="target.py:f", reference="ref.py:f", inputs="cases.jsonl")
    with pytest.raises(ConfigError):
        run_reference_oracle(tmp_path, cfg["oracle"])
    (tmp_path / "cases.jsonl").write_text('{"args": [1]}\n', encoding="utf-8")
    cfg = _cfg("reference", target="target.py:missing", reference="ref.py:f", inputs="cases.jsonl")
    with pytest.raises(ConfigError):
        run_reference_oracle(tmp_path, cfg["oracle"])
    cfg = _cfg("reference", target="target.py:f", reference="nope.py:f", inputs="cases.jsonl")
    with pytest.raises(ConfigError):
        run_reference_oracle(tmp_path, cfg["oracle"])
    cfg = _cfg("reference", target="target.py:f", reference="ref.py:f", inputs="cases.jsonl")
    (tmp_path / "cases.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(ConfigError):
        run_reference_oracle(tmp_path, cfg["oracle"])
    (tmp_path / "cases.jsonl").write_text("42\n", encoding="utf-8")
    cfg["oracle"]["target"] = "json:__name__"
    cfg["oracle"]["reference"] = "json:__name__"
    with pytest.raises(ConfigError):
        run_reference_oracle(tmp_path, cfg["oracle"])


def test_extract_counterexample():
    text = "Falsifying example: test_x(\n    x=10,\n)\n\nYou can reproduce..."
    assert "Falsifying example" in extract_counterexample(text) and "x=10" in extract_counterexample(text)
    assert extract_counterexample("E   AssertionError: bad value") == "AssertionError: bad value"
    assert "no minimized" in extract_counterexample("something else")


def test_property_oracle_pass_fail_and_collection_error(tmp_path: Path):
    (tmp_path / "oracle").mkdir()
    good = tmp_path / "oracle/test_good.py"
    good.write_text(
        "from hypothesis import given, settings, strategies as st\n"
        "@settings(max_examples=20, deadline=None)\n"
        "@given(st.integers(min_value=0, max_value=20))\n"
        "def test_square_non_negative(x):\n    assert x * x >= 0\n",
        encoding="utf-8",
    )
    res = run_property_oracle(tmp_path, {"property_tests": ["oracle/test_good.py"]})
    assert res["tests"] >= 1 and res["agreement"] == 1.0 and res["disagreements"] == []
    assert "duration_ms" in res

    bad = tmp_path / "oracle/test_bad.py"
    bad.write_text(
        "from hypothesis import given, settings, strategies as st\n"
        "@settings(max_examples=100, deadline=None)\n"
        "@given(st.integers(min_value=0, max_value=100))\n"
        "def test_less_than_ten(x):\n    assert x < 10\n",
        encoding="utf-8",
    )
    res = run_property_oracle(tmp_path, {"property_tests": ["oracle/test_bad.py"]})
    assert res["agreement"] < 1.0 and len(res["disagreements"]) == 1
    d = res["disagreements"][0]
    assert d["outcome"] == "failed" and ("Failing test case" in d["input"] or "Falsifying example" in d["input"]) and "10" in d["input"]
    assert "detail" in d

    broken = tmp_path / "oracle/test_broken.py"
    broken.write_text("import definitely_missing_module_xyz\n", encoding="utf-8")
    res = run_property_oracle(tmp_path, {"property_tests": ["oracle/test_broken.py"]})
    assert res["agreement"] == 0.0 and res["disagreements"]
