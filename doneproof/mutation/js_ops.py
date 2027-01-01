"""Token-based JavaScript / TypeScript mutation operators.

DoneProof does not need a full JS parser: every operator below replaces a single
token (or a single self-contained statement line) with a syntactically valid
alternative, so the mutated file stays parseable. Strings, template literals,
regular expressions and comments are tokenised as opaque units and are never
mutated from the inside. TypeScript generic angles (``Array<T>``) and JSX tags
are skipped for the ``<``/``>`` relational operator because they are not
comparisons.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Iterable

from ..util import sha256_text
from .operators import Mutant, _make_diff

NUMBER_RE = re.compile(
    r"(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][+-]?\d+)?)n?"
)
IDENT_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")

PUNCTUATORS = sorted(
    [
        ">>>=", "===", "!==", "**=", "&&=", "||=", "??=", ">>>", "...", "=>",
        "==", "!=", "<=", ">=", "&&", "||", "??", "?.", "++", "--", "+=", "-=",
        "*=", "/=", "%=", "&=", "|=", "^=", "**", "<<", ">>",
        "?", ";", ",", ".", "(", ")", "[", "]", "{", "}", "=", "+", "-", "*",
        "/", "%", "<", ">", "!", "&", "|", "^", "~", ":", "@", "#",
    ],
    key=len,
    reverse=True,
)

REGEX_PREFIX_KEYWORDS = {
    "return", "typeof", "instanceof", "in", "of", "new", "delete", "void",
    "do", "else", "case", "yield", "await", "throw",
}
JS_KEYWORDS = REGEX_PREFIX_KEYWORDS | {
    "if", "while", "for", "switch", "const", "let", "var", "function", "class",
    "extends", "import", "export", "from", "as", "interface", "type", "enum",
    "namespace", "declare", "async", "static", "get", "set", "default", "break",
    "continue", "try", "catch", "finally", "this", "super", "null", "undefined",
    "true", "false", "debugger", "with",
}
REGEX_PREFIX_PUNCT = {
    "(", ",", "=", ":", "[", "!", "&", "|", "?", "{", "}", ";", "=>", "&&", "||",
    "??", "+=", "-=", "*=", "/=", "%=", "==", "===", "!=", "!==", "<", ">", "<=",
    ">=", "+", "-", "*", "%", "~", "^",
}

ROR_MAP = {
    "===": "!==", "!==": "===", "==": "!=", "!=": "==",
    "<": "<=", "<=": "<", ">": ">=", ">=": ">",
}
AOR_MAP = {"+": "-", "-": "+", "*": "/", "/": "*"}
COR_MAP = {"&&": "||", "||": "&&"}

SDL_SKIP_KEYWORDS = {
    "if", "for", "while", "do", "switch", "case", "default", "else", "try",
    "catch", "finally", "function", "class", "const", "let", "var", "import",
    "export", "return", "throw", "break", "continue", "interface", "type",
    "enum", "namespace", "declare", "async", "await", "yield",
}
CONTINUATION_ENDINGS = ("=", "(", ",", "+", "-", "*", "/", "%", "&", "|", "^",
                        "?", ":", ".", "[", "{", "=>", "&&", "||", "??", "!")

OP_ORDER = {"AOR": 0, "ROR": 1, "COR": 2, "LCR": 3, "UOI": 4, "SDL": 5, "RVR": 6, "CRR": 7}


class JsTokenizeError(Exception):
    pass


@dataclass(frozen=True)
class JsToken:
    kind: str
    text: str
    start: int
    end: int
    line: int
    col: int


def _advance(text: str, line: int, col: int) -> tuple[int, int]:
    newlines = text.count("\n")
    if newlines:
        return line + newlines, len(text) - text.rfind("\n") - 1
    return line, col + len(text)


def _scan_string(src: str, i: int) -> int:
    quote = src[i]
    j = i + 1
    n = len(src)
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == quote:
            return j + 1
        if c == "\n":
            raise JsTokenizeError("unterminated string literal")
        j += 1
    raise JsTokenizeError("unterminated string literal")


def _scan_template(src: str, i: int) -> int:
    j = i + 1
    n = len(src)
    depth = 0
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if depth == 0 and c == "`":
            return j + 1
        if c == "$" and j + 1 < n and src[j + 1] == "{":
            depth += 1
            j += 2
            continue
        if depth > 0 and c == "}":
            depth -= 1
            j += 1
            continue
        j += 1
    raise JsTokenizeError("unterminated template literal")


def _scan_regex(src: str, i: int) -> int | None:
    j = i + 1
    n = len(src)
    in_class = False
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == "\n":
            return None
        if in_class:
            if c == "]":
                in_class = False
        elif c == "[":
            in_class = True
        elif c == "/":
            j += 1
            while j < n and src[j].isalpha():
                j += 1
            return j
        j += 1
    return None


def tokenize(source: str, include_comments: bool = False) -> list[JsToken]:
    tokens: list[JsToken] = []
    i = 0
    n = len(source)
    line = 1
    col = 0

    def emit(kind: str, end: int) -> None:
        nonlocal i, line, col
        text = source[i:end]
        tokens.append(JsToken(kind, text, i, end, line, col))
        line, col = _advance(text, line, col)
        i = end

    while i < n:
        c = source[i]
        if c in " \t\r\n\f\v":
            j = i + 1
            while j < n and source[j] in " \t\r\n\f\v":
                j += 1
            line, col = _advance(source[i:j], line, col)
            i = j
            continue
        if source.startswith("//", i):
            j = source.find("\n", i)
            j = n if j < 0 else j
            if include_comments:
                emit("comment", j)
            else:
                line, col = _advance(source[i:j], line, col)
                i = j
            continue
        if source.startswith("/*", i):
            j = source.find("*/", i + 2)
            if j < 0:
                raise JsTokenizeError("unterminated block comment")
            end = j + 2
            if include_comments:
                emit("comment", end)
            else:
                line, col = _advance(source[i:end], line, col)
                i = end
            continue
        if c in "'\"":
            emit("string", _scan_string(source, i))
            continue
        if c == "`":
            emit("template", _scan_template(source, i))
            continue
        if c.isdigit() or (c == "." and i + 1 < n and source[i + 1].isdigit()):
            match = NUMBER_RE.match(source, i)
            if match and match.end() > i:
                emit("number", match.end())
                continue
        if c.isalpha() or c in "_$":
            match = IDENT_RE.match(source, i)
            if match:
                emit("word", match.end())
                continue
        if c == "/":
            prev = tokens[-1] if tokens else None
            allowed = prev is None or (
                (prev.kind == "word" and prev.text in REGEX_PREFIX_KEYWORDS)
                or (prev.kind == "punct" and prev.text in REGEX_PREFIX_PUNCT)
            )
            if allowed:
                end = _scan_regex(source, i)
                if end is not None:
                    emit("regex", end)
                    continue
        for punct in PUNCTUATORS:
            if source.startswith(punct, i):
                emit("punct", i + len(punct))
                break
        else:
            emit("punct", i + 1)
    return tokens


def _is_operand(tok: JsToken | None) -> bool:
    if tok is None:
        return False
    if tok.kind == "word":
        return tok.text not in JS_KEYWORDS
    return tok.kind in {"number", "string", "template", "regex"} or tok.text in {")", "]", "}"}


def _balanced(source: str) -> bool:
    try:
        tokens = tokenize(source)
    except JsTokenizeError:
        return False
    stack: list[str] = []
    pairs = {")": "(", "]": "[", "}": "{"}
    for tok in tokens:
        if tok.kind != "punct":
            continue
        if tok.text in "([{":
            stack.append(tok.text)
        elif tok.text in pairs:
            if not stack or stack.pop() != pairs[tok.text]:
                return False
    return not stack


@dataclass
class _JsCandidate:
    op: str
    start: int
    end: int
    replacement: str
    line: int
    col: int
    original: str


def _line_spans(source: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    offset = 0
    for line in source.splitlines(keepends=True):
        spans.append((offset, offset + len(line), line))
        offset += len(line)
    return spans


def _symbolic_ops(code: str) -> str:
    text = code.strip()
    if not text:
        return ""
    return text.split()[0]


def _token_candidates(
    tokens: list[JsToken], rel: str, enabled: set[str], changed_lines: set[int] | None,
) -> list[_JsCandidate]:
    candidates: list[_JsCandidate] = []
    typed = rel.endswith((".ts", ".tsx", ".mts", ".cts"))
    jsx = rel.endswith((".jsx", ".tsx"))

    def allowed(tok: JsToken) -> bool:
        return changed_lines is None or tok.line in changed_lines

    for idx, tok in enumerate(tokens):
        if not allowed(tok):
            continue
        if "CRR" in enabled:
            replacement = _crr_token(tokens, idx)
            if replacement is not None:
                candidates.append(_JsCandidate("CRR", tok.start, tok.end, replacement, tok.line, tok.col, tok.text))
        if tok.kind != "punct":
            continue
        prev = tokens[idx - 1] if idx > 0 else None
        nxt = tokens[idx + 1] if idx + 1 < len(tokens) else None
        text = tok.text
        binary = _is_operand(prev)
        unary = not binary

        if "AOR" in enabled and text in AOR_MAP and binary and _is_operand(nxt):
            candidates.append(_JsCandidate("AOR", tok.start, tok.end, AOR_MAP[text], tok.line, tok.col, text))
        if "ROR" in enabled and text in ROR_MAP and binary:
            if text in {"<", ">", "<=", ">="} and (typed or jsx):
                continue
            candidates.append(_JsCandidate("ROR", tok.start, tok.end, ROR_MAP[text], tok.line, tok.col, text))
        if "COR" in enabled and text in COR_MAP and binary:
            candidates.append(_JsCandidate("COR", tok.start, tok.end, COR_MAP[text], tok.line, tok.col, text))
        if "LCR" in enabled and text == "!" and unary and nxt is not None:
            candidates.append(_JsCandidate("LCR", tok.start, tok.end, "", tok.line, tok.col, "!"))
        if "UOI" in enabled and text in {"-", "+"} and unary and _is_operand(nxt):
            candidates.append(_JsCandidate("UOI", tok.start, tok.end, "", tok.line, tok.col, text))
        if "CRR" in enabled:
            replacement = _crr_token(tokens, idx)
            if replacement is not None:
                candidates.append(_JsCandidate("CRR", tok.start, tok.end, replacement, tok.line, tok.col, text))
    return candidates


def _crr_token(tokens: list[JsToken], idx: int) -> str | None:
    tok = tokens[idx]
    prev = tokens[idx - 1] if idx > 0 else None
    if tok.kind == "word" and tok.text in {"true", "false"}:
        return "false" if tok.text == "true" else "true"
    if tok.kind == "number":
        raw = tok.text.replace("_", "")
        suffix = "n" if raw.endswith("n") else ""
        body = raw[:-1] if suffix else raw
        try:
            value = int(body, 0) if body.lower().startswith(("0x", "0b", "0o")) else float(body)
        except ValueError:
            return None
        if value == 1:
            return "0" + suffix
        return "1" + suffix
    if tok.kind == "string":
        if prev is not None and prev.kind == "word" and prev.text in {"from", "import", "require", "export"}:
            return None
        inner = tok.text[1:-1]
        if not inner:
            return None
        return tok.text[0] * 2
    return None


def _statement_candidates(
    source: str, enabled: set[str], changed_lines: set[int] | None,
) -> list[_JsCandidate]:
    candidates: list[_JsCandidate] = []
    spans = _line_spans(source)
    previous_code_line = ""
    for line_no, (start, end, raw) in enumerate(spans, start=1):
        code = raw.rstrip("\n").rstrip("\r")
        stripped = code.strip()
        if "SDL" in enabled and stripped and (changed_lines is None or line_no in changed_lines):
            head = _symbolic_ops(stripped)
            keyword = head.split(".")[0].split("(")[0]
            if (
                stripped.endswith(";")
                and not stripped.startswith(("//", "/*", "*"))
                and stripped not in {"}", "};"}
                and keyword not in SDL_SKIP_KEYWORDS
                and not previous_code_line.endswith(CONTINUATION_ENDINGS)
                and _balanced(stripped)
            ):
                candidates.append(_JsCandidate("SDL", start, end, "", line_no, 0, stripped))
        if "RVR" in enabled and stripped and (changed_lines is None or line_no in changed_lines):
            match = re.match(r"^(\s*)return\s+([^;\n]+?)\s*;?\s*$", code)
            if match:
                expr = match.group(2).strip()
                if expr != "undefined" and _balanced(expr):
                    indent = match.group(1)
                    newline = "\n" if raw.endswith("\n") else ""
                    candidates.append(_JsCandidate("RVR", start, end, f"{indent}return undefined;{newline}", line_no, 0, f"return {expr};"))
        if stripped:
            previous_code_line = stripped
    return candidates


def _materialize(rel: str, source: str, cand: _JsCandidate) -> Mutant | None:
    new_source = source[:cand.start] + cand.replacement + source[cand.end:]
    if new_source == source:
        return None
    if not _balanced(new_source):
        return None
    diff = _make_diff(rel, source, new_source)
    mid = hashlib.sha256(
        f"{rel}:{cand.op}:{cand.line}:{cand.col}:{cand.replacement}:{sha256_text(new_source)}".encode()
    ).hexdigest()[:16]
    return Mutant(
        id=mid, file=rel, line=cand.line, col=cand.col, op=cand.op,
        original=cand.original[:240], replacement=(cand.replacement[:240] or "<deleted>"),
        source=new_source, diff=diff,
    )


def generate_js_mutants(
    rel: str,
    source: str,
    operators: Iterable[str],
    changed_lines: set[int] | None = None,
    limit: int | None = None,
) -> tuple[list[Mutant], dict[str, Any]]:
    enabled = set(operators)
    try:
        tokens = tokenize(source)
    except JsTokenizeError:
        return [], {"candidates": 0, "invalid": 0, "parse_error": 1}
    candidates = _token_candidates(tokens, rel, enabled, changed_lines)
    candidates += _statement_candidates(source, enabled, changed_lines)
    candidates.sort(key=lambda c: (c.line, c.col, OP_ORDER.get(c.op, 99)))
    mutants: list[Mutant] = []
    invalid = 0
    for cand in candidates:
        if limit is not None and len(mutants) >= limit:
            break
        mutant = _materialize(rel, source, cand)
        if mutant is None:
            invalid += 1
            continue
        mutants.append(mutant)
    return mutants, {"candidates": len(candidates), "invalid": invalid, "parse_error": 0}
