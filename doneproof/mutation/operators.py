from __future__ import annotations

import ast
import copy
import difflib
import hashlib
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..util import sha256_text

OPERATOR_INFO: dict[str, dict[str, str]] = {
    "AOR": {"name": "Arithmetic Operator Replacement", "example": "a + b -> a - b; a * b -> a / b"},
    "ROR": {"name": "Relational Operator Replacement", "example": "a < b -> a <= b; a == b -> a != b"},
    "COR": {"name": "Conditional Operator Replacement", "example": "a and b -> a or b"},
    "LCR": {"name": "Logical Connector Removal", "example": "not x -> x"},
    "UOI": {"name": "Unary Operator Insertion/Removal", "example": "-x -> x; +x -> x; a + b -> -(a + b)"},
    "SDL": {"name": "Statement Deletion", "example": "assignment or call statement deleted"},
    "RVR": {"name": "Return Value Replacement", "example": "return x -> return None"},
    "CRR": {"name": "Constant Replacement", "example": "True -> False; 0 -> 1; 'abc' -> ''"},
}

AOR_MAP: dict[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult, ast.FloorDiv: ast.Div,
}
ROR_MAP: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Is: ast.IsNot, ast.IsNot: ast.Is,
    ast.In: ast.NotIn, ast.NotIn: ast.In,
}
COR_MAP: dict[type[ast.boolop], type[ast.boolop]] = {ast.And: ast.Or, ast.Or: ast.And}
UOI_INSERT_OPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod)


@dataclass
class Mutant:
    id: str
    file: str
    line: int
    col: int
    op: str
    original: str
    replacement: str
    source: str
    diff: str
    status: str = "pending"
    detail: str = ""
    cached: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "op": self.op,
            "original": self.original,
            "replacement": self.replacement,
            "diff": self.diff,
            "status": self.status,
        }


def _key(node: ast.AST) -> tuple[Any, ...]:
    return (
        type(node).__name__,
        getattr(node, "lineno", None),
        getattr(node, "col_offset", None),
        getattr(node, "end_lineno", None),
        getattr(node, "end_col_offset", None),
    )


def _is_main_guard(test: ast.AST) -> bool:
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or len(test.comparators) != 1:
        return False
    left, right = test.left, test.comparators[0]
    return (
        isinstance(left, ast.Name) and left.id == "__name__"
        and isinstance(test.ops[0], ast.Eq)
        and isinstance(right, ast.Constant) and right.value == "__main__"
    )


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body:
            first = body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                ids.add(id(first.value))
                ids.add(id(first))
    return ids


def _crr_value(value: Any) -> Any:
    if isinstance(value, bool):
        return not value
    if isinstance(value, int):
        if value == 0:
            return 1
        if value == 1:
            return 0
        return 0
    if isinstance(value, float):
        if value == 0.0:
            return 1.0
        if value == 1.0:
            return 0.0
        return 0.0
    if isinstance(value, str):
        return "" if value else None
    return None


def _unary_operand_ids(tree: ast.Module) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            ids.add(id(node.operand))
    return ids


def _allowed_line(node: ast.AST, lines: set[int] | None) -> bool:
    if lines is None:
        return True
    return getattr(node, "lineno", None) in lines


@dataclass
class _Candidate:
    op: str
    key: tuple[Any, ...]
    line: int
    col: int
    replacement: ast.AST | None
    remove: bool
    original: str
    new_text: str


def _collect_candidates(tree: ast.Module, operators: Iterable[str], changed_lines: set[int] | None) -> list[_Candidate]:
    enabled = set(operators)
    doc_ids = _docstring_ids(tree)
    unary_operand_ids = _unary_operand_ids(tree)
    candidates: list[_Candidate] = []

    def add_node(op: str, node: ast.AST, replacement: ast.AST | None, remove: bool, new_text: str) -> None:
        if not _allowed_line(node, changed_lines):
            return
        candidates.append(_Candidate(
            op=op, key=_key(node), line=node.lineno, col=node.col_offset,  # type: ignore[attr-defined]
            replacement=replacement, remove=remove,
            original=ast.unparse(node)[:240], new_text=new_text,
        ))

    class Collector(ast.NodeVisitor):
        def visit_If(self, node: ast.If) -> None:
            if _is_main_guard(node.test):
                return
            self.generic_visit(node)

        def visit_BinOp(self, node: ast.BinOp) -> None:
            if "AOR" in enabled and type(node.op) in AOR_MAP:
                repl = copy.deepcopy(node)
                repl.op = AOR_MAP[type(node.op)]()
                add_node("AOR", node, repl, False, ast.unparse(repl))
            if (
                "UOI" in enabled and isinstance(node.op, UOI_INSERT_OPS)
                and id(node) not in unary_operand_ids
            ):
                repl = ast.UnaryOp(op=ast.USub(), operand=copy.deepcopy(node))
                add_node("UOI", node, repl, False, ast.unparse(repl))
            self.generic_visit(node)

        def visit_Compare(self, node: ast.Compare) -> None:
            if "ROR" in enabled:
                for i, op in enumerate(node.ops):
                    if type(op) in ROR_MAP:
                        repl = copy.deepcopy(node)
                        repl.ops[i] = ROR_MAP[type(op)]()
                        add_node("ROR", node, repl, False, ast.unparse(repl))
            self.generic_visit(node)

        def visit_BoolOp(self, node: ast.BoolOp) -> None:
            if "COR" in enabled and type(node.op) in COR_MAP:
                repl = copy.deepcopy(node)
                repl.op = COR_MAP[type(node.op)]()
                add_node("COR", node, repl, False, ast.unparse(repl))
            self.generic_visit(node)

        def visit_UnaryOp(self, node: ast.UnaryOp) -> None:
            if isinstance(node.op, ast.Not) and "LCR" in enabled:
                add_node("LCR", node, copy.deepcopy(node.operand), False, ast.unparse(node.operand))
            if isinstance(node.op, (ast.USub, ast.UAdd)) and "UOI" in enabled:
                add_node("UOI", node, copy.deepcopy(node.operand), False, ast.unparse(node.operand))
            self.generic_visit(node)

        def visit_Assign(self, node: ast.Assign) -> None:
            if "SDL" in enabled:
                add_node("SDL", node, None, True, "<deleted>")
            self.generic_visit(node)

        def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
            if "SDL" in enabled:
                add_node("SDL", node, None, True, "<deleted>")
            self.generic_visit(node)

        def visit_AugAssign(self, node: ast.AugAssign) -> None:
            if "SDL" in enabled:
                add_node("SDL", node, None, True, "<deleted>")
            self.generic_visit(node)

        def visit_Expr(self, node: ast.Expr) -> None:
            if "SDL" in enabled and isinstance(node.value, ast.Call) and id(node) not in doc_ids:
                add_node("SDL", node, None, True, "<deleted>")
            self.generic_visit(node)

        def visit_Return(self, node: ast.Return) -> None:
            if "RVR" in enabled and node.value is not None:
                is_none = isinstance(node.value, ast.Constant) and node.value.value is None
                if not is_none:
                    repl = ast.Return(value=ast.Constant(value=None))
                    add_node("RVR", node, repl, False, "return None")
            self.generic_visit(node)

        def visit_Constant(self, node: ast.Constant) -> None:
            if "CRR" in enabled and id(node) not in doc_ids and isinstance(node.value, (bool, int, float, str)):
                new_value = _crr_value(node.value)
                if new_value is not None and not (
                    type(new_value) is type(node.value) and new_value == node.value
                ):
                    repl = ast.Constant(value=new_value)
                    add_node("CRR", node, repl, False, repr(new_value))
            self.generic_visit(node)

    Collector().visit(tree)
    order = {op: i for i, op in enumerate(OPERATOR_INFO)}
    candidates.sort(key=lambda c: (c.line, c.col, order.get(c.op, 99), c.key))
    return candidates


class _SingleTransformer(ast.NodeTransformer):
    def __init__(self, key: tuple[Any, ...], replacement: ast.AST | None, remove: bool) -> None:
        self.key = key
        self.replacement = replacement
        self.remove = remove
        self.hit = False

    def visit(self, node: ast.AST) -> Any:
        if self.hit:
            return node
        if _key(node) == self.key:
            if self.remove:
                self.hit = True
                return None
            self.hit = True
            repl = copy.deepcopy(self.replacement)
            return ast.copy_location(repl, node)
        return super().visit(node)


def _ensure_bodies(tree: ast.Module) -> None:
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and not body:
            pass_node = ast.Pass()
            ast.copy_location(pass_node, node)
            body.append(pass_node)


def _make_diff(rel: str, old: str, new: str) -> str:
    diff = difflib.unified_diff(
        old.splitlines(), new.splitlines(), fromfile=f"a/{rel}", tofile=f"b/{rel}", lineterm="", n=2,
    )
    text = "\n".join(diff)
    return text[:3000]


def materialize(rel: str, tree: ast.Module, old_source: str, candidate: _Candidate) -> Mutant | None:
    cloned = copy.deepcopy(tree)
    transformer = _SingleTransformer(candidate.key, candidate.replacement, candidate.remove)
    mutated = transformer.visit(cloned)
    if not transformer.hit or not isinstance(mutated, ast.Module):
        return None
    _ensure_bodies(mutated)
    ast.fix_missing_locations(mutated)
    try:
        new_source = ast.unparse(mutated) + "\n"
        compile(new_source, rel, "exec")
    except (SyntaxError, ValueError):
        return None
    diff = _make_diff(rel, old_source, new_source)
    mid = hashlib.sha256(f"{rel}:{candidate.op}:{candidate.line}:{candidate.col}:{candidate.new_text}:{sha256_text(new_source)}".encode()).hexdigest()[:16]
    return Mutant(
        id=mid, file=rel, line=candidate.line, col=candidate.col, op=candidate.op,
        original=candidate.original, replacement=candidate.new_text,
        source=new_source, diff=diff,
    )


def generate_mutants(
    rel: str,
    source: str,
    operators: Iterable[str],
    changed_lines: set[int] | None = None,
    limit: int | None = None,
) -> tuple[list[Mutant], dict[str, int]]:
    """Generate real mutants for one file.

    Returns (mutants, stats) where stats counts candidates and invalid mutants.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return [], {"candidates": 0, "invalid": 0, "parse_error": 1}
    candidates = _collect_candidates(tree, operators, changed_lines)
    mutants: list[Mutant] = []
    invalid = 0
    for cand in candidates:
        if limit is not None and len(mutants) >= limit:
            break
        mutant = materialize(rel, tree, source, cand)
        if mutant is None:
            invalid += 1
            continue
        mutants.append(mutant)
    return mutants, {"candidates": len(candidates), "invalid": invalid, "parse_error": 0}
