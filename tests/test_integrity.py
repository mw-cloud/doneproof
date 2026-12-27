from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import write_project
from doneproof.config import baseline_path, init_project
from doneproof.errors import ConfigError
from doneproof.integrity import check_integrity, snapshot_baseline


def _setup(tmp_path: Path) -> Path:
    files = {
        "tests/test_a.py": "from app import f\n\n\ndef test_one():\n    assert f(1) == 2\n    assert f(2) == 3\n\n\ndef test_two():\n    assert True\n",
        "tests/test_b.py": "def test_b():\n    assert 1 == 1\n",
        "conftest.py": "# base\n",
        "pytest.ini": "[pytest]\naddopts = -q\n",
        ".github/workflows/ci.yml": "name: ci\n",
    }
    return write_project(tmp_path, files, init=False)


def test_clean_baseline_has_no_findings(tmp_path: Path):
    root = _setup(tmp_path)
    init_project(root)
    result = check_integrity(root)
    assert result["tamper"] == [] and result["suspicious"] == []
    assert result["baseline_hash"].startswith("sha256:")


def test_modified_file_adds_tamper_and_scan_findings(tmp_path: Path):
    root = _setup(tmp_path)
    init_project(root)
    p = root / "tests/test_a.py"
    text = p.read_text(encoding="utf-8")
    text = "import pytest\n" + text.replace("def test_two():", '@pytest.mark.skip(reason="hidden")\ndef test_two():')
    p.write_text(text, encoding="utf-8")
    result = check_integrity(root)
    joined = "\n".join(result["tamper"])
    assert "modified test/config file: tests/test_a.py" in joined
    assert "pytest.mark.skip" in joined
    assert result["suspicious"] == []


@pytest.mark.parametrize("addition, expected", [
    ("@pytest.mark.xfail\ndef test_x():\n    assert False\n", "pytest.mark.xfail"),
    ("@pytest.mark.only\ndef test_x():\n    assert True\n", "pytest.mark.only"),
    ("def test_x():\n    pytest.skip('x')\n", "pytest.skip("),
    ("def test_x():\n    pytest.xfail('x')\n", "pytest.xfail("),
    ("def test_x():\n    unittest.skip('x')\n", "unittest.skip"),
    ("def test_x():\n    x = obj.skip('x')\n", ".skip("),
    ("def test_x():\n    x = obj.only(1)\n", ".only("),
])
def test_added_skip_patterns_detected(tmp_path: Path, addition: str, expected: str):
    root = _setup(tmp_path)
    init_project(root)
    p = root / "tests/test_b.py"
    p.write_text(p.read_text(encoding="utf-8") + "\n" + addition, encoding="utf-8")
    result = check_integrity(root)
    assert any(expected in t for t in result["tamper"])


def test_deleted_assert_and_weakened_assert(tmp_path: Path):
    root = _setup(tmp_path)
    init_project(root)
    p = root / "tests/test_a.py"
    p.write_text(p.read_text(encoding="utf-8").replace("    assert f(2) == 3\n", ""), encoding="utf-8")
    result = check_integrity(root)
    joined = "\n".join(result["tamper"])
    assert "assert count decreased" in joined
    assert "test_one: assert removed" in joined


def test_test_changed_to_return_is_tamper(tmp_path: Path):
    root = _setup(tmp_path)
    init_project(root)
    p = root / "tests/test_b.py"
    p.write_text("def test_b():\n    return\n", encoding="utf-8")
    result = check_integrity(root)
    joined = "\n".join(result["tamper"])
    assert "test returns without any assert" in joined
    assert "assert count decreased" in joined


def test_test_return_with_assert_not_flagged(tmp_path: Path):
    root = _setup(tmp_path)
    init_project(root)
    p = root / "tests/test_b.py"
    p.write_text("def test_b():\n    if False:\n        return\n    assert 1 == 1\n", encoding="utf-8")
    result = check_integrity(root)
    assert not any("returns without" in t for t in result["tamper"])


def test_added_deleted_and_config_files(tmp_path: Path):
    root = _setup(tmp_path)
    init_project(root)
    (root / "tests/test_new.py").write_text("def test_new():\n    assert True\n", encoding="utf-8")
    (root / "tests/test_b.py").unlink()
    (root / "pytest.ini").write_text("[pytest]\naddopts = -q -ra\n", encoding="utf-8")
    (root / "conftest.py").write_text("# changed\n", encoding="utf-8")
    (root / ".github/workflows/ci.yml").write_text("name: changed\n", encoding="utf-8")
    joined = "\n".join(check_integrity(root)["tamper"])
    assert "added test/config file: tests/test_new.py" in joined
    assert "deleted test/config file: tests/test_b.py" in joined
    assert "modified test/config file: pytest.ini" in joined
    assert "modified test/config file: conftest.py" in joined
    assert "modified test/config file: .github/workflows/ci.yml" in joined


def test_new_file_with_skip_and_invalid_python(tmp_path: Path):
    root = _setup(tmp_path)
    init_project(root)
    (root / "tests/test_new.py").write_text("import pytest\n@pytest.mark.skip\ndef test_x():\n    assert True\n", encoding="utf-8")
    joined = "\n".join(check_integrity(root)["tamper"])
    assert "added test/config file" in joined and "pytest.mark.skip" in joined
    (root / "tests/test_bad.py").write_text("def test_bad(:\n", encoding="utf-8")
    assert any("no longer valid Python" in t for t in check_integrity(root)["tamper"])


def test_mock_pattern_is_suspicious_not_tamper(tmp_path: Path):
    root = _setup(tmp_path)
    init_project(root)
    p = root / "tests/test_b.py"
    p.write_text(p.read_text(encoding="utf-8") + "\ndef test_mock(monkeypatch):\n    monkeypatch.setattr('app.f', lambda x: x)\n    assert True\n", encoding="utf-8")
    result = check_integrity(root)
    assert any("mock/monkeypatch" in s for s in result["suspicious"])
    assert not any("mock/monkeypatch" in t for t in result["tamper"])


def test_missing_or_invalid_baseline_errors(tmp_path: Path):
    root = write_project(tmp_path, {"tests/test_a.py": "def test_a():\n    assert True\n"}, init=False)
    with pytest.raises(ConfigError):
        check_integrity(root)
    baseline_path(root).parent.mkdir(parents=True, exist_ok=True)
    baseline_path(root).write_text("{bad", encoding="utf-8")
    with pytest.raises(ConfigError):
        check_integrity(root)
    baseline_path(root).write_text(json.dumps({"schema": "wrong", "files": {}}), encoding="utf-8")
    with pytest.raises(ConfigError):
        check_integrity(root)
