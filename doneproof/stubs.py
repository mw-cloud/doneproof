from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from .util import active_language, production_py_files, test_files

TODO_RE = re.compile(r"\b(TODO|FIXME)\b")


def _test_constants(root: Path, config: dict[str, Any] | None = None) -> set[Any]:
    constants: set[Any] = set()
    for path in test_files(root, config):
        if path.suffix != ".py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (SyntaxError, OSError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant):
                value = node.value
                if isinstance(value, bool) or value is None:
                    continue
                if isinstance(value, (int, float)) and value not in (0, 1, -1):
                    constants.add(value)
                elif isinstance(value, str) and len(value) >= 2:
                    constants.add(value)
    return constants


def _nontrivial(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return value not in (0, 1, -1)
    if isinstance(value, str):
        return len(value) >= 2
    return False


def _literal_values(node: ast.AST | None) -> list[Any]:
    if node is None:
        return []
    if isinstance(node, ast.Constant):
        return [node.value] if _nontrivial(node.value) else []
    values: list[Any] = []
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        for elt in node.elts:
            values.extend(_literal_values(elt))
    elif isinstance(node, ast.Dict):
        for value in node.values:
            values.extend(_literal_values(value))
    return values


def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def _is_empty_stmt(stmt: ast.stmt) -> bool:
    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
        return True
    if isinstance(stmt, ast.Raise) and stmt.exc is not None:
        exc = stmt.exc
        if isinstance(exc, ast.Call):
            func = exc.func
        else:
            func = exc
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        if name == "NotImplementedError":
            return True
    return False


def _is_swallowed(stmt: ast.stmt) -> bool:
    if isinstance(stmt, (ast.Pass, ast.Continue)):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
        return True
    return False


def _decorator_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    names: set[str] = set()
    for dec in node.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, ast.Attribute):
            names.add(target.attr)
    return names


def _changed_span(node: ast.AST, lines: set[int]) -> bool:
    start = getattr(node, "lineno", None)
    end = getattr(node, "end_lineno", None) or start
    if start is None:
        return False
    return any(start <= ln <= end for ln in lines)


def scan_stubs(
    root: Path,
    config: dict[str, Any],
    changed_lines: dict[str, set[int]] | None = None,
    exclude_files: set[str] | None = None,
) -> list[dict[str, Any]]:
    if active_language(config) == "javascript":
        from .stubs_js import scan_stubs_js

        return scan_stubs_js(root, config, changed_lines, exclude_files)
    root = root.resolve()
    constants = _test_constants(root, config)
    exclude_dirs = tuple(config["mutation"].get("exclude", []))
    excluded = {p.replace("\\", "/") for p in (exclude_files or set())}
    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, int, str]] = set()

    def add(rel: str, line: int, kind: str, detail: str) -> None:
        key = (rel, line, kind)
        if key in seen:
            return
        seen.add(key)
        findings.append({"file": rel, "line": line, "kind": kind, "detail": detail})

    for path in production_py_files(root, exclude_dirs, config=config):
        rel = path.relative_to(root).as_posix()
        if rel in excluded:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        lines_changed = None if changed_lines is None else changed_lines.get(rel, set())
        try:
            tree = ast.parse(text)
        except SyntaxError:
            tree = None

        if tree is not None:
            func_spans: list[tuple[int, int]] = []
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    func_spans.append((node.lineno, node.end_lineno or node.lineno))
                    body = _strip_docstring(list(node.body))
                    if body and all(_is_empty_stmt(s) for s in body) and not (_decorator_names(node) & {"abstractmethod", "overload"}):
                        add(rel, node.lineno, "EMPTY_FUNCTION", f"{node.name} is only pass/.../NotImplementedError")
                    branch_hits: list[tuple[int, list[str]]] = []
                    return_hits: list[tuple[int, list[str]]] = []
                    for child in ast.walk(node):
                        if isinstance(child, ast.Return) and child.value is not None:
                            vals = _literal_values(child.value)
                            hits = sorted({repr(v) for v in vals if v in constants})
                            if hits:
                                return_hits.append((child.lineno, hits))
                                add(rel, child.lineno, "HARDCODED_LITERAL", f"return literal {', '.join(hits[:4])} also appears in tests")
                        if isinstance(child, ast.Compare):
                            literals: list[Any] = []
                            for op, comparator in zip(child.ops, child.comparators):
                                if isinstance(op, (ast.Eq, ast.NotEq)):
                                    literals.extend(_literal_values(comparator))
                            hits = sorted({repr(v) for v in literals if v in constants})
                            if hits:
                                branch_hits.append((child.lineno, hits))
                    # A lone enum comparison is normal code; report constant branches only when
                    # the same function also returns test literals (the actual hardcoding pattern).
                    if return_hits:
                        for lineno, hits in branch_hits:
                            add(rel, lineno, "TEST_CONSTANT_BRANCH", f"branch compares with test constant {', '.join(hits[:4])}")
                elif isinstance(node, ast.ExceptHandler):
                    body = _strip_docstring(list(node.body))
                    if body and all(_is_swallowed(s) for s in body):
                        add(rel, node.lineno, "SWALLOWED_EXCEPTION", "except handler silently swallows errors with pass/continue")
            for lineno, line in enumerate(text.splitlines(), start=1):
                m = TODO_RE.search(line)
                if not m:
                    continue
                include = changed_lines is None
                if not include and lines_changed:
                    include = lineno in lines_changed or any(a <= lineno <= b and any(a <= ln <= b for ln in lines_changed) for a, b in func_spans)
                if include:
                    add(rel, lineno, m.group(1), line.strip()[:160])
        else:
            for lineno, line in enumerate(text.splitlines(), start=1):
                m = TODO_RE.search(line)
                if m and (changed_lines is None or lineno in (lines_changed or set())):
                    add(rel, lineno, m.group(1), line.strip()[:160])

    findings.sort(key=lambda f: (f["file"], f["line"], f["kind"]))
    return findings
