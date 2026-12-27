from __future__ import annotations

import importlib
import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from .errors import ConfigError
from .runner import execute_argv
from .util import build_env, sha256_text


def validate_oracle_config(root: Path, config: dict[str, Any]) -> None:
    oracle = config["oracle"]
    mode = oracle.get("mode", "none")
    if mode == "none":
        return
    if mode == "reference":
        for key in ("target", "reference", "inputs"):
            val = oracle.get(key)
            if not isinstance(val, str) or not val.strip():
                raise ConfigError(f"oracle.mode=reference requires oracle.{key} (e.g. 'app.tax:calculate')")
            if ":" not in val and key != "inputs":
                raise ConfigError(f"oracle.{key} must look like 'path.py:function' or 'module:function'")
        inputs = root / oracle["inputs"]
        if not inputs.is_file():
            raise ConfigError(f"oracle.inputs file not found: {inputs}")
        tol = oracle.get("tolerance", 0.0)
        if isinstance(tol, bool) or not isinstance(tol, (int, float)) or tol < 0:
            raise ConfigError("oracle.tolerance must be a non-negative number")
        return
    if mode == "property":
        files = oracle.get("property_tests") or []
        if not files:
            raise ConfigError("oracle.mode=property requires oracle.property_tests")
        for rel in files:
            if not (root / rel).is_file():
                raise ConfigError(f"property test file not found: {rel}")
        return
    raise ConfigError("oracle.mode must be one of: none, reference, property")


def oracle_excluded_files(config: dict[str, Any]) -> set[str]:
    oracle = config["oracle"]
    files: set[str] = set()
    if oracle.get("mode") == "reference":
        spec = oracle.get("reference") or ""
        lhs = spec.rsplit(":", 1)[0] if ":" in spec else spec
        if lhs.endswith(".py") or "/" in lhs or "\\" in lhs:
            files.add(lhs.replace("\\", "/"))
        elif lhs:
            # Dotted module spec (e.g. oracle.reference:add) maps to its source file(s).
            dotted = lhs.replace(".", "/")
            files.add(dotted + ".py")
            files.add(dotted + "/__init__.py")
    else:
        for rel in oracle.get("property_tests") or []:
            files.add(str(rel).replace("\\", "/"))
    return files


def _safe_repr(value: Any, limit: int = 240) -> str:
    try:
        text = repr(value)
    except Exception:
        text = f"<unrepr {type(value).__name__}>"
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _values_equal(a: Any, b: Any, tol: float) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if isinstance(a, float) or isinstance(b, float):
            if math.isnan(a) or math.isnan(b):
                return math.isnan(a) and math.isnan(b)
            if math.isinf(a) or math.isinf(b):
                return a == b
            return abs(a - b) <= tol + tol * max(abs(a), abs(b)) if tol > 0 else a == b
        return a == b
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_values_equal(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a.keys()) == set(b.keys()) and all(_values_equal(a[k], b[k], tol) for k in a)
    try:
        return bool(a == b)
    except Exception:
        return False


def _call(fn: Callable[..., Any], args: list[Any], kwargs: dict[str, Any]) -> tuple[str, Any]:
    try:
        return "ok", fn(*args, **kwargs)
    except BaseException as exc:  # noqa: BLE001 - oracle must observe every failure mode
        if isinstance(exc, KeyboardInterrupt):
            raise
        return "exc", exc


def _normalize(outcome: tuple[str, Any]) -> tuple[str, str, Any]:
    kind, value = outcome
    if kind == "ok":
        return "ok", "", value
    exc = value
    return "exc", type(exc).__name__, f"{type(exc).__name__}: {exc}"


def _signature(a: tuple[str, str, Any], b: tuple[str, str, Any]) -> tuple[str, ...]:
    if a[0] == "ok" and b[0] == "ok":
        return ("ok", "ok")
    return (a[0], a[1], b[0], b[1])


def _evaluate(
    target: Callable[..., Any], reference: Callable[..., Any], args: list[Any], kwargs: dict[str, Any], tol: float
) -> dict[str, Any]:
    a = _normalize(_call(target, args, kwargs))
    b = _normalize(_call(reference, args, kwargs))
    if a[0] == "ok" and b[0] == "ok":
        agree = _values_equal(a[2], b[2], tol)
    elif a[0] == "exc" and b[0] == "exc":
        agree = a[1] == b[1]
    else:
        agree = False
    return {
        "agree": agree,
        "a": _safe_repr(a[2]) if a[0] == "ok" else a[2],
        "b": _safe_repr(b[2]) if b[0] == "ok" else b[2],
        "sig": _signature(a, b),
    }


def _shrink_candidates(value: Any) -> list[Any]:
    out: list[Any] = []
    if isinstance(value, bool):
        if value:
            out.append(False)
        return out
    if isinstance(value, int):
        if value != 0:
            out.append(0)
            half = int(value / 2)
            if half != value:
                out.append(half)
            out.append(value - 1 if value > 0 else value + 1)
    elif isinstance(value, float):
        if value != 0.0 and math.isfinite(value):
            out.extend([0.0, value / 2.0])
            out.append(value - 1.0 if value > 0 else value + 1.0)
    elif isinstance(value, str):
        if value:
            out.append("")
            out.extend([value[: len(value) // 2], value[len(value) // 2 :], value[:-1], value[1:]])
    elif isinstance(value, list):
        if value:
            out.append([])
            for i in range(len(value) - 1, -1, -1):
                out.append(value[:i] + value[i + 1 :])
            for i, item in enumerate(value):
                for cand in _shrink_candidates(item)[:4]:
                    out.append(value[:i] + [cand] + value[i + 1 :])
    elif isinstance(value, dict):
        keys = sorted(value.keys(), key=lambda k: str(k))
        for k in keys:
            out.append({kk: vv for kk, vv in value.items() if kk != k})
        for k in keys:
            for cand in _shrink_candidates(value[k])[:4]:
                out.append({**value, k: cand})
    seen: list[Any] = []
    for cand in out:
        if cand != value and cand not in seen:
            seen.append(cand)
    return seen


def _shrink_case(
    target: Callable[..., Any], reference: Callable[..., Any], original: dict[str, Any], tol: float, max_steps: int = 120
) -> dict[str, Any]:
    args = list(original.get("args", []))
    kwargs = dict(original.get("kwargs", {}))
    first = _evaluate(target, reference, args, kwargs, tol)
    expected_sig = first["sig"]
    steps = 0
    improved = True
    while improved and steps < max_steps:
        improved = False
        for key in list(kwargs.keys()):
            for cand in _shrink_candidates(kwargs[key]):
                trial_kwargs = {**kwargs, key: cand}
                res = _evaluate(target, reference, args, trial_kwargs, tol)
                steps += 1
                if not res["agree"] and res["sig"] == expected_sig:
                    kwargs = trial_kwargs
                    improved = True
                    break
                if steps >= max_steps:
                    break
            if improved or steps >= max_steps:
                break
        if improved:
            continue
        for i in range(len(args)):
            for cand in _shrink_candidates(args[i]):
                trial_args = args[:i] + [cand] + args[i + 1 :]
                res = _evaluate(target, reference, trial_args, kwargs, tol)
                steps += 1
                if not res["agree"] and res["sig"] == expected_sig:
                    args = trial_args
                    improved = True
                    break
                if steps >= max_steps:
                    break
            if improved or steps >= max_steps:
                break
    return {"args": args, "kwargs": kwargs}


def _load_inputs(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    cases: list[Any] = []
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(text)
        except Exception as exc:
            raise ConfigError(f"cannot parse oracle inputs {path}: {exc}") from exc
        cases = data if isinstance(data, list) else [data]
    else:
        for lineno, line in enumerate(text.splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            try:
                cases.append(json.loads(line))
            except Exception as exc:
                raise ConfigError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
    normalized: list[dict[str, Any]] = []
    for i, case in enumerate(cases):
        if isinstance(case, dict) and ("args" in case or "kwargs" in case):
            args = case.get("args", [])
            kwargs = case.get("kwargs", {})
            if not isinstance(args, list) or not isinstance(kwargs, dict):
                raise ConfigError(f"oracle input {i}: args must be a list and kwargs a mapping")
            normalized.append({"args": list(args), "kwargs": dict(kwargs)})
        elif isinstance(case, list):
            normalized.append({"args": list(case), "kwargs": {}})
        else:
            normalized.append({"args": [case], "kwargs": {}})
    if not normalized:
        raise ConfigError(f"oracle inputs file is empty: {path}")
    return normalized


def _load_callable(root: Path, spec: str, role: str) -> tuple[Callable[..., Any], list[str]]:
    if ":" not in spec:
        raise ConfigError(f"invalid callable spec: {spec!r}")
    lhs, attr_path = spec.rsplit(":", 1)
    touched: list[str] = []
    if lhs.endswith(".py") or "/" in lhs or "\\" in lhs:
        path = Path(lhs)
        if not path.is_absolute():
            path = (root / lhs).resolve()
        if not path.is_file():
            raise ConfigError(f"oracle {role} file not found: {path}")
        module_name = f"_doneproof_{role}_{sha256_text(str(path))[:10]}"
        module_spec = importlib.util.spec_from_file_location(module_name, str(path))
        if module_spec is None or module_spec.loader is None:
            raise ConfigError(f"cannot load oracle {role} module: {path}")
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[module_name] = module
        touched.append(module_name)
        try:
            module_spec.loader.exec_module(module)
        except Exception as exc:
            raise ConfigError(f"failed to import oracle {role} {path}: {exc}") from exc
    else:
        top = lhs.split(".")[0]
        before = set(sys.modules)
        try:
            module = importlib.import_module(lhs)
        except Exception as exc:
            raise ConfigError(f"failed to import oracle {role} module {lhs!r}: {exc}") from exc
        touched.extend(name for name in sys.modules if name not in before and name == top or name.startswith(top + "."))
    obj: Any = module
    try:
        for part in attr_path.split("."):
            if not part:
                raise AttributeError(part)
            obj = getattr(obj, part)
    except AttributeError as exc:
        raise ConfigError(f"oracle {role} callable {attr_path!r} not found in {lhs!r}") from exc
    if not callable(obj):
        raise ConfigError(f"oracle {role} {spec!r} is not callable")
    return obj, touched


def _run_reference_oracle_impl(root: Path, oracle_cfg: dict[str, Any]) -> dict[str, Any]:
    root = root.resolve()
    spec_target = oracle_cfg["target"]
    spec_ref = oracle_cfg["reference"]
    tol = float(oracle_cfg.get("tolerance", 0.0))
    cases = _load_inputs(root / oracle_cfg["inputs"])
    root_str = str(root)
    old_path = list(sys.path)
    before_modules = set(sys.modules)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    try:
        target, _ = _load_callable(root, spec_target, "target")
        reference, _ = _load_callable(root, spec_ref, "reference")
        disagreements: list[dict[str, Any]] = []
        agreed = 0
        for case in cases:
            args, kwargs = case["args"], case["kwargs"]
            res = _evaluate(target, reference, args, kwargs, tol)
            if res["agree"]:
                agreed += 1
                continue
            minimal = _shrink_case(target, reference, case, tol)
            final = _evaluate(target, reference, minimal["args"], minimal["kwargs"], tol)
            disagreements.append({
                "input": minimal,
                "original_input": case,
                "a": final["a"],
                "b": final["b"],
                "minimal": True,
            })
        total = len(cases)
        return {
            "mode": "reference",
            "target": spec_target,
            "reference": spec_ref,
            "cases": total,
            "agreement": round(agreed / total, 4) if total else 1.0,
            "disagreements": disagreements,
        }
    finally:
        sys.path[:] = old_path
        for name in list(sys.modules):
            if name not in before_modules:
                mod = sys.modules.get(name)
                mod_file = getattr(mod, "__file__", None)
                try:
                    if mod_file and Path(mod_file).resolve().is_relative_to(root):
                        sys.modules.pop(name, None)
                except Exception:
                    pass


def run_reference_oracle(root: Path, oracle_cfg: dict[str, Any]) -> dict[str, Any]:
    """In-process helper retained for library/tests; engine uses run_reference_oracle_isolated."""
    return _run_reference_oracle_impl(root, oracle_cfg)


def run_reference_oracle_isolated(root: Path, oracle_cfg: dict[str, Any], offline: bool = False) -> dict[str, Any]:
    root = root.resolve()
    tmp = Path(tempfile.mkdtemp(prefix="doneproof-oracle-ref-")).resolve()
    request_path = tmp / "request.json"
    response_path = tmp / "response.json"
    request_path.write_text(json.dumps({"root": str(root), "oracle": oracle_cfg}), encoding="utf-8")
    worker = Path(__file__).resolve().parent / "_oracle_worker.py"
    argv = [sys.executable, str(worker), str(request_path), str(response_path)]
    try:
        proc = subprocess.run(
            argv, cwd=str(root), env=build_env(root, offline=offline),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
        )
    except subprocess.TimeoutExpired as exc:
        raise ConfigError("reference oracle timed out") from exc
    except OSError as exc:
        raise ConfigError(f"cannot start reference oracle worker: {exc}") from exc
    finally:
        pass
    try:
        if not response_path.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()[:500]
            raise ConfigError(f"reference oracle worker failed (exit {proc.returncode}): {detail}")
        payload = json.loads(response_path.read_text(encoding="utf-8"))
        if not payload.get("ok"):
            raise ConfigError(payload.get("error") or "reference oracle worker failed")
        return payload["result"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def extract_counterexample(longrepr: str) -> str:
    lines = longrepr.splitlines()
    markers = ("Falsifying example:", "Failing test case:")
    for i, line in enumerate(lines):
        marker = next((m for m in markers if m in line), None)
        if not marker:
            continue
        block = [line[line.index(marker):].strip()]
        for nxt in lines[i + 1 :]:
            if not nxt.strip():
                break
            if nxt.startswith(("You can reproduce", "Explanation:")):
                break
            cleaned = re.sub(r"^E\s{1,4}", "", nxt).rstrip()
            block.append(cleaned)
            if len(block) >= 16:
                break
            if len(block) > 1 and cleaned.strip() == ")":
                break
        return "\n".join(block).strip()
    for line in lines:
        if "AssertionError" in line:
            return "AssertionError: " + line.split("AssertionError", 1)[-1].lstrip(": ").strip()
    return "no minimized example reported by the property test runner"


def run_property_oracle(root: Path, oracle_cfg: dict[str, Any], offline: bool = False) -> dict[str, Any]:
    root = root.resolve()
    files = list(oracle_cfg["property_tests"])
    tmp = Path(tempfile.mkdtemp(prefix="doneproof-oracle-")).resolve()
    report_path = tmp / "report.json"
    from .runner import isolate_pytest_config, pytest_bootstrap_argv

    argv = pytest_bootstrap_argv([
        "-q", "-p", "doneproof._pytest_plugin",
        f"--doneproof-report={report_path}", "--tb=short", f"--rootdir={root}", *files,
    ])
    argv = isolate_pytest_config(argv, root)
    try:
        res = execute_argv(argv, root, report_path, timeout_ms=300000, env=build_env(root, offline=offline))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    nodes: dict[str, dict[str, Any]] = res.get("nodes", {})
    disagreements: list[dict[str, Any]] = []
    passed = 0
    for nodeid, rec in nodes.items():
        outcome = rec.get("outcome")
        if outcome == "passed":
            passed += 1
            continue
        longrepr = rec.get("longrepr", "")
        counterexample = extract_counterexample(longrepr)
        disagreements.append({
            "test": nodeid,
            "outcome": outcome,
            "input": counterexample,
            "minimal": counterexample,
            "a": f"property outcome: {outcome}",
            "b": "property must hold",
            "detail": longrepr[:2500],
        })
    if res["timed_out"]:
        disagreements.append({
            "test": "oracle property run", "outcome": "timeout", "input": "timeout",
            "minimal": "timeout", "a": "timed out", "b": "property must hold",
            "detail": f"property tests exceeded timeout; stderr: {res['stderr'][:500]}",
        })
    elif res["exit_code"] != 0 and not disagreements:
        detail = (res["stdout"] + "\n" + res["stderr"]).strip()[:2500]
        disagreements.append({
            "test": ", ".join(files), "outcome": "error", "input": "pytest collection/usage error",
            "minimal": "pytest collection/usage error", "a": f"pytest exited {res['exit_code']}",
            "b": "property must hold", "detail": detail,
        })
    total = passed + len(disagreements)
    return {
        "mode": "property",
        "files": files,
        "tests": total,
        "passed": passed,
        "agreement": round(passed / total, 4) if total else 1.0,
        "disagreements": disagreements,
        "duration_ms": res["duration_ms"],
    }


def run_oracle(root: Path, config: dict[str, Any], offline: bool = False) -> dict[str, Any]:
    validate_oracle_config(root, config)
    mode = config["oracle"].get("mode", "none")
    if mode == "none":
        return {"mode": "none", "agreement": None, "disagreements": []}
    if mode == "reference":
        return run_reference_oracle_isolated(root, config["oracle"], offline=offline)
    return run_property_oracle(root, config["oracle"], offline=offline)
