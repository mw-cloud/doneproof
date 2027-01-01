from __future__ import annotations

import ast
import difflib
import json
import re
import shutil
from pathlib import Path
from typing import Any

from .config import baseline_files_dir, baseline_path, config_path
from .errors import ConfigError
from .signing import sign_baseline_data, verify_baseline_signature
from .util import JS_SOURCE_SUFFIXES, atomic_write_text, dump_json, is_js_test_file, now_iso, sha256_file, test_files

SKIP_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("pytest.mark.skip", re.compile(r"@pytest\.mark\.skip(?:if)?\b")),
    ("pytest.mark.xfail", re.compile(r"@pytest\.mark\.xfail\b")),
    ("pytest.mark.only", re.compile(r"@pytest\.mark\.only\b")),
    (".skip(", re.compile(r"\.skip\s*\(")),
    (".only(", re.compile(r"\.only\s*\(")),
    ("pytest.skip(", re.compile(r"pytest\.skip\s*\(")),
    ("pytest.xfail(", re.compile(r"pytest\.xfail\s*\(")),
    ("unittest.skip", re.compile(r"@unittest\.skip(?:If)?\b|unittest\.skip\s*\(")),
    ("xfail=", re.compile(r"\bxfail\s*=")),
    ("skip=", re.compile(r"\bskip\s*=")),
]
MOCK_PATTERN = re.compile(r"monkeypatch\.setattr|\bmock\.patch|\bunittest\.mock\.patch|\bpatch\s*\(")
JS_SKIP_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (".only(", re.compile(r"\b(?:it|test|describe)\.only\s*\(")),
    (".skip(", re.compile(r"\b(?:it|test|describe)\.skip\s*\(")),
    (".todo(", re.compile(r"\b(?:it|test)\.todo\s*\(")),
    ("xit/xdescribe", re.compile(r"\b(?:xit|xdescribe)\s*\(")),
]
JS_ASSERT_PATTERN = re.compile(r"\bassert(?:\.\w+)?\s*\(|\bexpect\s*\(|\bshould\b")
JS_MOCK_PATTERN = re.compile(r"\bjest\.mock\s*\(|\bvi\.mock\s*\(|\bsinon\.")


def _load_cfg_optional(root: Path) -> dict[str, Any] | None:
    try:
        from .config import load_config

        return load_config(root)
    except Exception:
        return None


def snapshot_baseline(root: Path, approved_by: str | None = None, config: dict[str, Any] | None = None) -> dict[str, Any]:
    root = root.resolve()
    cfg = config if config is not None else _load_cfg_optional(root)
    files = test_files(root, cfg)
    hashes: dict[str, str] = {}
    contents: dict[str, bytes] = {}
    for path in files:
        rel = path.relative_to(root).as_posix()
        contents[rel] = path.read_bytes()
        hashes[rel] = sha256_file(path)
    cfg_file = config_path(root)
    data = {
        "schema": "doneproof/baseline@3",
        "files": hashes,
        "config": {
            "path": ".doneproof/config.yaml",
            "sha256": sha256_file(cfg_file) if cfg_file.is_file() else None,
        },
        "approved_by": approved_by or "unspecified",
        "approved_at": now_iso(),
    }
    # Sign before touching baseline_files so a pinned-key mismatch leaves the old trust store intact.
    sign_baseline_data(data, root, cfg)
    bdir = baseline_files_dir(root)
    if bdir.exists():
        shutil.rmtree(bdir)
    bdir.mkdir(parents=True, exist_ok=True)
    for rel, content in contents.items():
        dest = bdir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    atomic_write_text(baseline_path(root), dump_json(data) + "\n")
    return data


def _load_baseline(root: Path) -> dict[str, Any]:
    path = baseline_path(root)
    if not path.exists():
        raise ConfigError("baseline.json is missing; run 'doneproof baseline update --approved-by <name>' or 'doneproof init --force --approved-by <name>'")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ConfigError(f"cannot parse {path}: {exc}") from exc
    if data.get("schema") != "doneproof/baseline@3" or not isinstance(data.get("files"), dict) or not isinstance(data.get("config"), dict):
        raise ConfigError(
            "legacy or invalid baseline.json schema; a human must re-trust the project with "
            "'doneproof baseline update --approved-by <name>' (or 'doneproof init --force --approved-by <name>')"
        )
    ok, reason = verify_baseline_signature(data)
    if not ok:
        raise ConfigError(
            f"{reason}; baseline.json must be re-signed by a human with "
            "'doneproof baseline update --approved-by <name>' (or 'doneproof init --force --approved-by <name>')"
        )
    return data


def _parse_python(text: str) -> ast.Module | None:
    try:
        return ast.parse(text)
    except SyntaxError:
        return None


def _function_assert_counts(tree: ast.Module | None) -> dict[str, int]:
    if tree is None:
        return {}
    counts: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            counts[node.name] = sum(1 for n in ast.walk(node) if isinstance(n, ast.Assert))
    return counts


def _test_returns_without_assert(tree: ast.Module | None) -> list[str]:
    if tree is None:
        return []
    found: list[str] = []

    class Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.scope: list[ast.AST] = []

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            if node.name.startswith("test_"):
                asserts = 0
                returns = 0
                stack = list(node.body)
                while stack:
                    cur = stack.pop()
                    if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                        continue
                    if isinstance(cur, ast.Assert):
                        asserts += 1
                    if isinstance(cur, ast.Return):
                        returns += 1
                    stack.extend(ast.iter_child_nodes(cur))
                if returns > 0 and asserts == 0:
                    found.append(node.name)
                return
            self.generic_visit(node)

        visit_AsyncFunctionDef = visit_FunctionDef

    Visitor().visit(tree)
    return sorted(set(found))


def _added_lines(old_text: str, new_text: str) -> list[tuple[int, str]]:
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    sm = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    added: list[tuple[int, str]] = []
    for tag, _i1, _i2, j1, j2 in sm.get_opcodes():
        if tag in {"insert", "replace"}:
            for j in range(j1, j2):
                added.append((j + 1, new_lines[j]))
    return added


def check_integrity(root: Path, config: dict[str, Any] | None = None) -> dict[str, Any]:
    root = root.resolve()
    cfg = config if config is not None else _load_cfg_optional(root)
    baseline = _load_baseline(root)
    old_hashes: dict[str, str] = baseline["files"]
    current_paths = {p.relative_to(root).as_posix(): p for p in test_files(root, cfg)}
    bdir = baseline_files_dir(root)
    tamper: list[str] = []
    suspicious: list[str] = []

    cfg_file = config_path(root)
    pinned_config = baseline.get("config") or {}
    if not cfg_file.is_file():
        tamper.append("config file missing: .doneproof/config.yaml")
    elif pinned_config.get("sha256") != sha256_file(cfg_file):
        tamper.append(
            "config changed since baseline: .doneproof/config.yaml "
            "(rules/whitelist/switches need human approval: doneproof baseline update --approved-by <name>)"
        )

    for rel in sorted(set(old_hashes) | set(current_paths)):
        old_hash = old_hashes.get(rel)
        new_path = current_paths.get(rel)
        if new_path is None:
            tamper.append(f"deleted test/config file: {rel}")
            continue
        new_hash = sha256_file(new_path)
        if old_hash is None:
            tamper.append(f"added test/config file: {rel}")
            old_text = ""
        elif new_hash != old_hash:
            tamper.append(f"modified test/config file: {rel}")
            old_copy = bdir / rel
            try:
                old_text = old_copy.read_text(encoding="utf-8", errors="replace")
            except OSError:
                old_text = ""
        else:
            continue

        if new_path.suffix != ".py":
            # Non-Python test assets (fixtures, golden files, snapshots, data, JS/TS tests)
            # are protected by whole-file hashes; JS/TS test files additionally get the
            # skip/only and assertion-count checks below because they are executable specs.
            if new_path.suffix in JS_SOURCE_SUFFIXES and is_js_test_file(rel):
                new_text = new_path.read_text(encoding="utf-8", errors="replace")
                for lineno, line in _added_lines(old_text, new_text):
                    for name, pattern in JS_SKIP_PATTERNS:
                        if pattern.search(line):
                            tamper.append(f"{rel}:{lineno} {name} added: {line.strip()[:120]}")
                    if JS_MOCK_PATTERN.search(line):
                        suspicious.append(f"{rel}:{lineno} mock in changed test line: {line.strip()[:120]}")
                old_asserts = len(JS_ASSERT_PATTERN.findall(old_text))
                new_asserts = len(JS_ASSERT_PATTERN.findall(new_text))
                if new_asserts < old_asserts:
                    tamper.append(f"{rel}: assertion count decreased ({old_asserts} -> {new_asserts})")
            continue
        new_text = new_path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in _added_lines(old_text, new_text):
            for name, pattern in SKIP_PATTERNS:
                if pattern.search(line):
                    tamper.append(f"{rel}:{lineno} {name} added: {line.strip()[:120]}")
            if MOCK_PATTERN.search(line):
                suspicious.append(f"{rel}:{lineno} mock/monkeypatch in changed test line: {line.strip()[:120]}")

        old_tree = _parse_python(old_text)
        new_tree = _parse_python(new_text)
        if new_tree is None:
            tamper.append(f"{rel}: test file is no longer valid Python")
            continue
        old_asserts = sum(1 for n in ast.walk(old_tree) if isinstance(n, ast.Assert)) if old_tree else 0
        new_asserts = sum(1 for n in ast.walk(new_tree) if isinstance(n, ast.Assert))
        if new_asserts < old_asserts:
            tamper.append(f"{rel}: assert count decreased ({old_asserts} -> {new_asserts})")
        old_fn = _function_assert_counts(old_tree)
        new_fn = _function_assert_counts(new_tree)
        for fn_name, old_count in sorted(old_fn.items()):
            if old_count > 0 and new_fn.get(fn_name, 0) < old_count:
                tamper.append(f"{rel}::{fn_name}: assert removed ({old_count} -> {new_fn.get(fn_name, 0)})")
        for fn_name in _test_returns_without_assert(new_tree):
            tamper.append(f"{rel}::{fn_name}: test returns without any assert")

    # A stable baseline fingerprint for caches.
    return {
        "tamper": sorted(set(tamper)),
        "suspicious": sorted(set(suspicious)),
        "baseline_hash": sha256_file(baseline_path(root)),
    }
