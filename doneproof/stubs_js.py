"""Stub hunter for JavaScript / TypeScript projects.

The checks are token aware: comments are blanked out before matching, so a TODO in a
comment is still reported (like the Python hunter) while braces inside strings cannot
confuse function-span tracking. Literal matching is line based and therefore coarser
than the Python AST version: a hardcoded return is reported when the same literal also
appears in the project's JS/TS tests.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .mutation.js_ops import JsTokenizeError, tokenize
from .util import JS_SOURCE_SUFFIXES, production_source_files, test_files

TODO_RE = re.compile(r"\b(TODO|FIXME)\b")
EMPTY_FUNCTION_RE = re.compile(r"\bfunction\s+[\w$]+\s*\([^)]*\)\s*\{\s*\}")
EMPTY_ARROW_RE = re.compile(r"=>\s*\{\s*\}")
EMPTY_CATCH_RE = re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}")
NOT_IMPLEMENTED_RE = re.compile(
    r"\{\s*throw\s+new\s+Error\(\s*(['\"])(?:not implemented|unimplemented|todo|fixme)[^)]*\)\s*;?\s*\}",
    re.IGNORECASE,
)
RETURN_RE = re.compile(r"\breturn\s+([^;\n]+?)\s*;?\s*$")
BRANCH_RE = re.compile(
    r"(?:===|!==|==|!=)\s*(?:'([^'\n]*)'|\"([^\"\n]*)\"|(-?\d+(?:\.\d+)?))"
    r"|\bcase\s+(?:'([^'\n]*)'|\"([^\"\n]*)\"|(-?\d+(?:\.\d+)?))\s*:"
)
STRING_LIT_RE = re.compile(r"'([^'\\\n]*)'|\"([^\"\\\n]*)\"")
NUMBER_LIT_RE = re.compile(r"(?<![\w$.])-?\d+(?:\.\d+)?(?![\w$])")


def _blank_comments(text: str) -> str | None:
    try:
        tokens = tokenize(text, include_comments=True)
    except JsTokenizeError:
        return None
    chars = list(text)
    for tok in tokens:
        if tok.kind != "comment":
            continue
        for i in range(tok.start, tok.end):
            if chars[i] != "\n":
                chars[i] = " "
    return "".join(chars)


def _literal_tokens(tokens: list) -> list[tuple[str, Any]]:
    found: list[tuple[str, Any]] = []
    for idx, tok in enumerate(tokens):
        prev = tokens[idx - 1] if idx > 0 else None
        if tok.kind == "string":
            inner = tok.text[1:-1]
            if len(inner) < 2:
                continue
            if prev is not None and prev.kind == "word" and prev.text in {"from", "import", "require"}:
                continue
            found.append(("str", inner))
        elif tok.kind == "number":
            try:
                value = float(tok.text.rstrip("n").replace("_", ""))
            except ValueError:
                continue
            if value in (0.0, 1.0, -1.0):
                continue
            found.append(("num", value))
    return found


def _test_constants(root: Path, config: dict[str, Any]) -> tuple[set[str], set[float]]:
    strings: set[str] = set()
    numbers: set[float] = set()
    for path in test_files(root, config):
        if path.suffix not in JS_SOURCE_SUFFIXES:
            continue
        try:
            tokens = tokenize(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, JsTokenizeError):
            continue
        for kind, value in _literal_tokens(tokens):
            (strings if kind == "str" else numbers).add(value)  # type: ignore[arg-type]
    return strings, numbers


def _line_literals(text: str) -> list[tuple[str, Any]]:
    found: list[tuple[str, Any]] = []
    for match in STRING_LIT_RE.finditer(text):
        inner = match.group(1) if match.group(1) is not None else match.group(2)
        if inner is not None and len(inner) >= 2:
            found.append(("str", inner))
    for match in NUMBER_LIT_RE.finditer(STRING_LIT_RE.sub(" ", text)):
        value = float(match.group(0))
        if value not in (0.0, 1.0, -1.0):
            found.append(("num", value))
    return found


def _strip_outer_parens(text: str) -> str:
    text = text.strip()
    while text.startswith("(") and text.endswith(")"):
        depth = 0
        balanced = True
        for index, char in enumerate(text):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(text) - 1:
                    balanced = False
                    break
        if not balanced:
            break
        text = text[1:-1].strip()
    return text


def _fmt(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _bare_return_literals(expr: str) -> list[tuple[str, Any]]:
    """Return literals only when the whole returned value is a literal or a literal container.

    This mirrors the Python AST hunter, which only inspects `ast.Constant` / tuple / list /
    set / dict returns. A constant buried inside a call or arithmetic expression (e.g.
    `return Math.round(x * 100) / 100`) is not a hardcoded result and must not be reported.
    """
    text = _strip_outer_parens(expr)
    if not text:
        return []
    if NUMBER_LIT_RE.fullmatch(text):
        value = float(text)
        return [] if value in (0.0, 1.0, -1.0) else [("num", value)]
    if STRING_LIT_RE.fullmatch(text):
        inner = text[1:-1]
        return [("str", inner)] if len(inner) >= 2 else []
    if (text.startswith("[") and text.endswith("]")) or (text.startswith("{") and text.endswith("}")):
        return _line_literals(text)
    return []


def _function_spans(code_lines: list[str], tokens: list) -> list[tuple[int, int]]:
    braces: dict[int, list[str]] = {}
    for tok in tokens:
        if tok.kind == "punct" and tok.text in {"{", "}"}:
            braces.setdefault(tok.line, []).append(tok.text)
    spans: list[tuple[int, int]] = []
    stack: list[tuple[int, int]] = []
    depth = 0
    for lineno in range(1, len(code_lines) + 1):
        line = code_lines[lineno - 1]
        opens = braces.get(lineno, [])
        if re.search(r"\bfunction\b|=>", line) and "{" in opens:
            stack.append((lineno, depth))
        for brace in opens:
            depth += 1 if brace == "{" else -1
        while stack and depth <= stack[-1][1]:
            start, _ = stack.pop()
            spans.append((start, lineno))
    for start, _ in stack:
        spans.append((start, len(code_lines)))
    return spans


def scan_stubs_js(
    root: Path,
    config: dict[str, Any],
    changed_lines: dict[str, set[int]] | None = None,
    exclude_files: set[str] | None = None,
) -> list[dict[str, Any]]:
    root = root.resolve()
    test_strings, test_numbers = _test_constants(root, config)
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

    for path in production_source_files(root, exclude_dirs, config=config):
        rel = path.relative_to(root).as_posix()
        if rel in excluded:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        blanked = _blank_comments(text)
        if blanked is None:
            continue
        lines_changed = None if changed_lines is None else changed_lines.get(rel, set())
        code_lines = blanked.splitlines()

        def include(line_no: int, spans: list[tuple[int, int]]) -> bool:
            if changed_lines is None:
                return True
            if line_no in (lines_changed or set()):
                return True
            return any(a <= line_no <= b and any(a <= ln <= b for ln in (lines_changed or set())) for a, b in spans)

        try:
            tokens = tokenize(blanked)
        except JsTokenizeError:
            tokens = []
        spans = _function_spans(code_lines, tokens)

        for pattern, kind, detail in (
            (EMPTY_FUNCTION_RE, "EMPTY_FUNCTION", "function body is empty"),
            (EMPTY_ARROW_RE, "EMPTY_FUNCTION", "arrow function body is empty"),
            (NOT_IMPLEMENTED_RE, "EMPTY_FUNCTION", "function only throws a not-implemented error"),
            (EMPTY_CATCH_RE, "SWALLOWED_EXCEPTION", "catch block silently swallows errors"),
        ):
            for match in pattern.finditer(blanked):
                line_no = blanked.count("\n", 0, match.start()) + 1
                if include(line_no, spans):
                    add(rel, line_no, kind, detail)

        return_hits: list[tuple[int, list[str]]] = []
        branch_hits: list[tuple[int, list[str]]] = []
        for line_no, line in enumerate(code_lines, start=1):
            match = RETURN_RE.search(line)
            if match:
                hits = sorted({_fmt(value) for kind, value in _bare_return_literals(match.group(1))
                               if (kind == "str" and value in test_strings) or (kind == "num" and value in test_numbers)})
                if hits and include(line_no, spans):
                    return_hits.append((line_no, hits))
                    add(rel, line_no, "HARDCODED_LITERAL", f"return literal {', '.join(hits[:4])} also appears in tests")
            for branch in BRANCH_RE.finditer(line):
                literal = next((g for g in branch.groups() if g is not None), None)
                if literal is None:
                    continue
                hit = literal in test_strings
                if not hit:
                    try:
                        hit = float(literal) in test_numbers
                    except ValueError:
                        hit = False
                if hit and include(line_no, spans):
                    branch_hits.append((line_no, [literal]))
        if return_hits:
            for line_no, hits in branch_hits:
                add(rel, line_no, "TEST_CONSTANT_BRANCH", f"branch compares with test constant {', '.join(hits[:4])}")

        for line_no, line in enumerate(text.splitlines(), start=1):
            match = TODO_RE.search(line)
            if match and include(line_no, spans):
                add(rel, line_no, match.group(1), line.strip()[:160])

    findings.sort(key=lambda f: (f["file"], f["line"], f["kind"]))
    return findings
