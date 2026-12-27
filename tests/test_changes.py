from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from doneproof.changes import changed_lines
from doneproof.errors import ConfigError


def _git(root: Path, *args: str) -> None:
    env = None
    r = subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _init_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")


def test_changed_lines_none_and_empty():
    assert changed_lines(Path("."), None) is None
    assert changed_lines(Path("."), "") is None


def test_changed_lines_working_tree_and_untracked(tmp_path: Path):
    _init_repo(tmp_path)
    (tmp_path / "app.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")
    (tmp_path / "app.py").write_text("a = 1\nb = 20\nc = 3\nd = 4\n", encoding="utf-8")
    (tmp_path / "new.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    result = changed_lines(tmp_path, "HEAD")
    assert result is not None
    assert 2 in result["app.py"] and 4 in result["app.py"] and 1 not in result["app.py"] and 3 not in result["app.py"]
    assert result["new.py"] == {1, 2}


def test_changed_lines_between_commits(tmp_path: Path):
    _init_repo(tmp_path)
    (tmp_path / "app.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")
    (tmp_path / "app.py").write_text("def f(x):\n    y = x * 2\n    return y\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "change")
    result = changed_lines(tmp_path, "HEAD~1")
    assert result == {"app.py": {2, 3}}


def test_changed_lines_errors(tmp_path: Path):
    with pytest.raises(ConfigError):
        changed_lines(tmp_path, "HEAD")
    _init_repo(tmp_path)
    (tmp_path / "a.txt").write_text("x\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")
    with pytest.raises(ConfigError):
        changed_lines(tmp_path, "does-not-exist")
