from __future__ import annotations

import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .util import build_env, production_py_files, python_argv, split_command, test_files


def report_arg(report_path: Path) -> str:
    return f"--doneproof-report={report_path}"


def project_uses_hypothesis(root: Path, config: dict | None = None) -> bool:
    # Property oracle files run in their own pytest invocation, so only baseline test files matter here.
    oracle_files = set()
    if config:
        for rel in config.get("oracle", {}).get("property_tests") or []:
            try:
                oracle_files.add((root / rel).resolve())
            except OSError:
                pass
    paths = [p for p in test_files(root, config) if p.suffix == ".py" and p.resolve() not in oracle_files]
    for path in paths:
        try:
            if "hypothesis" in path.read_text(encoding="utf-8", errors="ignore"):
                return True
        except OSError:
            continue
    return False


_EMPTY_INI: Path | None = None
_EMPTY_INI_LOCK = threading.Lock()


def _pytest_config_in(directory: Path) -> Path | None:
    for name in ("pytest.ini", ".pytest.ini"):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    for name, marker in (
        ("pyproject.toml", "[tool.pytest.ini_options]"),
        ("tox.ini", "[pytest]"),
        ("setup.cfg", "[tool:pytest]"),
    ):
        path = directory / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if name == "tox.ini":
            if re.search(r"^\s*\[pytest\]\s*$", text, re.MULTILINE):
                return path
        elif marker in text:
            return path
    return None


def _has_project_pytest_config(root: Path) -> bool:
    return _pytest_config_in(Path(root)) is not None


def _find_ancestor_pytest_config(root: Path) -> Path | None:
    for parent in Path(root).resolve().parents:
        found = _pytest_config_in(parent)
        if found is not None:
            return found
    return None


def _enclosing_git_root(root: Path) -> Path | None:
    current = Path(root).resolve()
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _display_path(path: Path, root: Path) -> str:
    try:
        return path.relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(path)


def pytest_config_decision(root: Path) -> dict[str, str]:
    """Describe which pytest config applies: local, inherited within the same git repo, or isolated."""
    root = Path(root).resolve()
    local = _pytest_config_in(root)
    if local is not None:
        return {"mode": "project", "path": _display_path(local, root)}
    ancestor = _find_ancestor_pytest_config(root)
    if ancestor is None:
        return {"mode": "default"}
    git_root = _enclosing_git_root(root)
    if git_root is not None and ancestor.is_relative_to(git_root):
        # Monorepo/subpackage: plain pytest inherits the repo config, so DoneProof does too.
        return {"mode": "inherited-ancestor", "path": _display_path(ancestor, root)}
    return {"mode": "isolated-ancestor", "ignored_ancestor": _display_path(ancestor, root)}


def inherited_pytest_config(root: Path) -> Path | None:
    root = Path(root).resolve()
    if _pytest_config_in(root) is not None:
        return None
    ancestor = _find_ancestor_pytest_config(root)
    if ancestor is None:
        return None
    git_root = _enclosing_git_root(root)
    if git_root is not None and ancestor.is_relative_to(git_root):
        return ancestor
    return None


def _empty_pytest_ini() -> Path | None:
    global _EMPTY_INI
    with _EMPTY_INI_LOCK:
        if _EMPTY_INI is not None and _EMPTY_INI.exists():
            return _EMPTY_INI
        try:
            tmpdir = Path(tempfile.mkdtemp(prefix="doneproof-pytest-cfg-")).resolve()
            path = tmpdir / "pytest.ini"
            path.write_text("[pytest]\n", encoding="utf-8")
            atexit.register(shutil.rmtree, tmpdir, ignore_errors=True)
        except OSError:
            return None
        _EMPTY_INI = path
        return path


def isolate_pytest_config(argv: list[str], root: Path | None) -> list[str]:
    """Apply pytest config discovery semantics while keeping standalone projects portable.

    - project has its own pytest config: use it;
    - ancestor config inside the project's enclosing git repository: inherit it, exactly like plain pytest;
    - ancestor config outside any shared git repository (or no git repository): ignore it with an empty
      config so a standalone project behaves identically after being copied elsewhere.
    """
    if root is None:
        return argv
    if any(a == "-c" or a.startswith("--config-file") or re.match(r"^-c\S", a) for a in argv):
        return argv
    root = Path(root).resolve()
    if _has_project_pytest_config(root):
        return argv
    ancestor = _find_ancestor_pytest_config(root)
    if ancestor is not None:
        git_root = _enclosing_git_root(root)
        if git_root is not None and ancestor.is_relative_to(git_root):
            return argv
    ini = _empty_pytest_ini()
    if ini is None:
        return argv
    return [*argv, "-c", str(ini)]


PYTEST_BOOTSTRAP = Path(__file__).resolve().parent / "_pytest_bootstrap.py"


def split_pytest_command(parts: list[str]) -> list[str] | None:
    """Return pytest CLI args for a pytest/py.test or `python -m pytest` command, else None."""
    if not parts:
        return None
    if parts[0] in {"pytest", "py.test"}:
        return parts[1:]
    if parts[0] in {"python", "python3", "py"}:
        rest = parts[1:]
        i = 0
        while i < len(rest) and rest[i].startswith("-") and rest[i] != "-m":
            if rest[i] in {"-W", "-X", "-Q"}:
                i += 1
            i += 1
        if i + 1 < len(rest) and rest[i] == "-m" and rest[i + 1] in {"pytest", "py.test"}:
            return rest[i + 2:]
    return None


def pytest_bootstrap_argv(pytest_args: list[str]) -> list[str]:
    return [sys.executable, str(PYTEST_BOOTSTRAP), *pytest_args]


def resolve_executable(token: str) -> str:
    """Resolve the first token of a non-Python test command (npm, npx, node, pnpm, ...)."""
    if not token:
        raise ConfigError("test_command is empty")
    candidate = Path(token)
    if candidate.is_file():
        return str(candidate)
    found = shutil.which(token)
    if found:
        return found
    raise ConfigError(f"test command executable not found on PATH: {token}")


def build_test_argv(
    test_command: str, report_path: Path, extra_args: list[str] | None = None,
    root: Path | None = None, disable_hypothesis: bool = False, language: str = "python",
) -> list[str]:
    parts = split_command(test_command)
    if not parts:
        raise ConfigError("test_command is empty")
    if language != "python":
        return [resolve_executable(parts[0]), *parts[1:]]
    pytest_args = split_pytest_command(parts)
    argv = pytest_bootstrap_argv(pytest_args) if pytest_args is not None else python_argv(parts)
    if disable_hypothesis and not any(a in {"no:hypothesispytest", "hypothesispytest"} for a in argv):
        argv += ["-p", "no:hypothesispytest"]
    if "-p" not in argv or "doneproof._pytest_plugin" not in argv:
        argv += ["-p", "doneproof._pytest_plugin"]
    if not any(a.startswith("--doneproof-report") for a in argv):
        argv.append(report_arg(report_path))
    if root is not None and not any(a.startswith("--rootdir") for a in argv):
        argv.append(f"--rootdir={Path(root).resolve()}")
    if extra_args:
        argv += extra_args
    return isolate_pytest_config(argv, root)


def _to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def execute_argv(
    argv: list[str],
    cwd: Path,
    report_path: Path,
    timeout_ms: int,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    if report_path.exists():
        try:
            report_path.unlink()
        except OSError:
            pass
    started = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(
            argv, cwd=str(cwd), env=env if env is not None else build_env(cwd),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout_ms / 1000.0,
        )
        exit_code = proc.returncode
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = 124
        stdout = _to_text(exc.stdout)
        stderr = _to_text(exc.stderr)
    except OSError as exc:
        raise ConfigError(f"cannot run test command {argv!r}: {exc}") from exc
    duration_ms = int((time.monotonic() - started) * 1000)
    report: dict[str, Any] = {"nodes": {}, "collect_errors": [], "exitstatus": exit_code}
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "argv": argv,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "stdout": stdout,
        "stderr": stderr,
        "duration_ms": duration_ms,
        "nodes": report.get("nodes", {}) or {},
        "collect_errors": report.get("collect_errors", []) or [],
    }


def summarize_nodes(nodes: dict[str, dict[str, Any]]) -> dict[str, int]:
    counts = {"passed": 0, "failed": 0, "error": 0, "skipped": 0, "xfailed": 0, "xpassed": 0, "other": 0}
    for rec in nodes.values():
        outcome = rec.get("outcome", "other")
        if outcome in counts:
            counts[outcome] += 1
        else:
            counts["other"] += 1
    return counts


def wrap_with_coverage(argv: list[str], coverage_data: Path) -> list[str] | None:
    """Return a coverage-wrapped argv when the command is pytest, else None."""
    if len(argv) >= 2 and argv[0] == sys.executable and argv[1] == str(PYTEST_BOOTSTRAP):
        return [
            sys.executable, "-m", "coverage", "run", f"--data-file={coverage_data}",
            *argv[1:],
        ]
    if len(argv) >= 3 and argv[0] == sys.executable and argv[1] == "-m" and argv[2] == "pytest":
        return [
            sys.executable, "-m", "coverage", "run", f"--data-file={coverage_data}",
            "-m", "pytest", *argv[3:],
        ]
    return None


def measure_coverage(
    root: Path, coverage_data: Path, exclude_dirs: tuple[str, ...] = (),
    config: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if not coverage_data.exists():
        return None
    try:
        import coverage
        from coverage.parser import PythonParser
    except Exception:
        return None
    try:
        cov = coverage.Coverage(data_file=str(coverage_data))
        cov.load()
        data = cov.get_data()
    except Exception:
        return None
    # Read raw traced lines; count statements with coverage's own parser but with no
    # exclusion regex, so "# pragma: no cover" cannot shrink the denominator.
    measured: dict[str, set[int]] = {}
    try:
        for measured_file in data.measured_files() or []:
            try:
                measured[os.path.normcase(str(Path(measured_file).resolve()))] = set(data.lines(measured_file) or [])
            except OSError:
                continue
    except Exception:
        measured = {}
    total_statements = 0
    total_missing = 0
    files: list[dict[str, Any]] = []
    # Include every production file, even ones never imported: those count as fully uncovered.
    production = [p.resolve() for p in production_py_files(root, exclude_dirs, config=config)]
    for path in production:
        try:
            parser = PythonParser(filename=str(path), exclude=r"(?!)")
            parser.parse_source()
            statements = set(parser.statements)
        except Exception:
            continue
        n_stmt = len(statements)
        if n_stmt == 0:
            continue
        executed = measured.get(os.path.normcase(str(path)), set())
        n_miss = len(statements - executed)
        total_statements += n_stmt
        total_missing += n_miss
        files.append({
            "file": path.relative_to(root.resolve()).as_posix(),
            "statements": n_stmt,
            "covered": n_stmt - n_miss,
            "percent": round(100.0 * (n_stmt - n_miss) / n_stmt, 2),
        })
    if total_statements == 0:
        return None
    covered = total_statements - total_missing
    return {
        "percent": round(100.0 * covered / total_statements, 4),
        "covered_statements": covered,
        "statements": total_statements,
        "files": files,
    }


def run_baseline_tests(
    root: Path,
    config: dict[str, Any],
    report_path: Path,
    with_coverage: bool = False,
    coverage_data: Path | None = None,
    timeout_ms: int = 180000,
    offline: bool = False,
) -> dict[str, Any]:
    language = (config.get("language") or "python")
    argv = build_test_argv(
        config["test_command"], report_path, root=root,
        disable_hypothesis=language == "python" and not project_uses_hypothesis(root, config),
        language=language,
    )
    used_coverage = False
    if with_coverage and coverage_data is not None and language == "python":
        wrapped = wrap_with_coverage(argv, coverage_data)
        if wrapped is not None:
            argv = wrapped
            used_coverage = True
            sample = coverage_data.with_suffix(coverage_data.suffix + ".sample")
            try:
                sample.unlink()
            except OSError:
                pass
    env = build_env(root, offline=offline)
    if used_coverage:
        env["COVERAGE_FILE"] = str(coverage_data)
    result = execute_argv(argv, root, report_path, timeout_ms=timeout_ms, env=env)
    result["used_coverage"] = used_coverage
    result["language"] = language
    result["coverage"] = None
    if used_coverage and coverage_data is not None:
        result["coverage"] = measure_coverage(
            root, coverage_data, tuple(config["mutation"].get("exclude", [])), config=config,
        )
    return result
