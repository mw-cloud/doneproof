from __future__ import annotations

import base64
import fnmatch
import functools
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

HIDDEN_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "env", "node_modules", "build",
    "dist", ".eggs", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".tox", ".doneproof", ".coverage", "htmlcov", "site-packages",
}
TEST_DIR_NAMES = {"tests", "test", "__tests__"}
TEST_FILE_RE = re.compile(r"(^test_.*\.py$|.*_test\.py$|^conftest\.py$)")
DEFAULT_MONITOR_GLOBS = [
    "tests/**", "test/**", "fixtures/**", "golden/**", "snapshots/**", "__snapshots__/**",
    "testdata/**", "test_data/**", "**/*.snap", "**/*.golden",
]
PYTEST_CONFIG_NAMES = ("pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}-{secrets.token_hex(3)}")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}-{secrets.token_hex(3)}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def dump_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False)


def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_run_id() -> str:
    value = (int(time.time() * 1000) << 80) | secrets.randbits(80)
    chars = []
    for _ in range(26):
        chars.append(_ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def normalize_output(text: str, root: Path) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    root_str = str(root.resolve())
    for variant in {root_str, root_str.replace("\\", "/"), root_str.replace("/", "\\")}:
        if variant:
            text = text.replace(variant, "<ROOT>")
    text = re.sub(r"\bin \d+(?:\.\d+)?s\b", "in <TIME>", text)
    text = re.sub(r"\bin \d+(?:\.\d+)? seconds?\b", "in <TIME>", text)
    text = re.sub(r"\(\d+\.\d+s\)", "(<TIME>)", text)
    return text


def package_root() -> Path:
    return Path(__file__).resolve().parent.parent


def build_env(root: Path, extra_pythonpath: Iterable[Path] = (), offline: bool = False) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["NO_COLOR"] = "1"
    env["COLUMNS"] = "200"
    env.pop("DONEPROOF_OFFLINE", None)
    env.setdefault("HYPOTHESIS_DATABASE_DIRECTORY", str(Path(os.environ.get("TEMP", "/tmp")) / "doneproof-hypothesis-db"))
    paths = [str(p) for p in extra_pythonpath]
    if offline:
        env["DONEPROOF_OFFLINE"] = "1"
        paths.insert(0, str(package_root() / "doneproof" / "offline_guard"))
    paths.append(str(package_root()))
    existing = env.get("PYTHONPATH")
    if existing:
        paths.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def split_command(text: str) -> list[str]:
    """Split a configured test command without eating Windows backslash paths."""
    import shlex

    from .errors import ConfigError

    try:
        if os.name == "nt":
            tokens = shlex.split(text, posix=False)
            cleaned: list[str] = []
            for token in tokens:
                if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
                    token = token[1:-1]
                cleaned.append(token)
            return cleaned
        return shlex.split(text)
    except ValueError as exc:
        raise ConfigError(f"cannot parse test_command {text!r}: {exc}") from exc


def python_argv(parts: list[str]) -> list[str]:
    """Map the user's test command to this interpreter and pytest."""
    if not parts:
        return parts
    if parts[0] in ("python", "python3", "py"):
        return [sys.executable, *parts[1:]]
    if parts[0] in ("pytest", "py.test"):
        return [sys.executable, "-m", "pytest", *parts[1:]]
    return list(parts)


def is_test_file(rel: str) -> bool:
    p = Path(rel)
    return bool(TEST_FILE_RE.match(p.name)) or any(part in TEST_DIR_NAMES for part in p.parts[:-1])


def walk_files(root: Path, exclude_dirs: Iterable[str] = ()) -> list[Path]:
    excluded = set(HIDDEN_DIRS) | set(exclude_dirs)
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in excluded and not d.endswith(".egg-info")
            and (not d.startswith(".") or d in {".github", ".circleci"})
        )
        for name in sorted(filenames):
            p = Path(dirpath) / name
            rel = p.relative_to(root)
            if any(part in excluded for part in rel.parts[:-1]):
                continue
            found.append(p)
    return found


def _optional_config(root: Path) -> dict[str, Any] | None:
    try:
        from .config import load_config

        return load_config(root)
    except Exception:
        return None


def _pytest_config_text(root: Path) -> tuple[str, str] | None:
    """Return (filename, text) for the project's own pytest config, if any."""
    for name in PYTEST_CONFIG_NAMES:
        path = root / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if name in {"pytest.ini", ".pytest.ini"}:
            return name, text
        if name == "pyproject.toml" and "[tool.pytest.ini_options]" in text:
            return name, text
        if name == "tox.ini" and re.search(r"^\s*\[pytest\]\s*$", text, re.MULTILINE):
            return name, text
        if name == "setup.cfg" and "[tool:pytest]" in text:
            return name, text
    return None


def pytest_python_files(root: Path) -> list[str]:
    """python_files patterns from the project's pytest config, plus historical defaults."""
    patterns = ["test_*.py", "*_test.py", "conftest.py"]
    found = _pytest_config_text(root)
    if found:
        _name, text = found
        match = re.search(r"^\s*python_files\s*=\s*(.+)$", text, re.MULTILINE)
        if match:
            raw = match.group(1).strip()
            if raw.startswith("[") and raw.endswith("]"):
                raw = raw[1:-1]
            parts = [p.strip().strip("'\"") for p in re.split(r"[,\s]+", raw) if p.strip().strip("'\"")]
            if parts:
                patterns = parts
    return patterns


def matches_test_pattern(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, pat) for pat in patterns)


def production_py_files(root: Path, exclude_dirs: Iterable[str] = (), config: dict[str, Any] | None = None) -> list[Path]:
    root = Path(root).resolve()
    tracked_py = {
        p.relative_to(root).as_posix() for p in test_files(root, config) if p.suffix == ".py"
    }
    result = []
    for p in walk_files(root, exclude_dirs):
        if p.suffix != ".py":
            continue
        rel = p.relative_to(root).as_posix()
        if rel in tracked_py or is_test_file(rel):
            continue
        result.append(p)
    return result


def test_files(root: Path, config: dict[str, Any] | None = None) -> list[Path]:
    """Monitored test assets + test configuration + CI files."""
    root = Path(root).resolve()
    cfg = config if config is not None else _optional_config(root)
    globs = DEFAULT_MONITOR_GLOBS
    if isinstance(cfg, dict):
        integrity = cfg.get("integrity")
        if isinstance(integrity, dict) and isinstance(integrity.get("monitor_globs"), list):
            globs = [str(g) for g in integrity["monitor_globs"]]
    py_patterns = pytest_python_files(root)
    result: list[Path] = []
    for p in walk_files(root):
        rel = p.relative_to(root).as_posix()
        name = p.name
        if p.suffix in {".pyc", ".pyo"}:
            continue
        if p.suffix == ".py" and (is_test_file(rel) or matches_test_pattern(name, py_patterns)):
            result.append(p)
        elif name in {"pytest.ini", ".pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", "conftest.py"}:
            result.append(p)
        elif rel.startswith(".github/workflows/") and p.suffix in {".yml", ".yaml"}:
            result.append(p)
        elif rel in {".gitlab-ci.yml", ".circleci/config.yml"}:
            result.append(p)
        elif any(fnmatch.fnmatchcase(rel, pattern) for pattern in globs):
            result.append(p)
    contract_rel = "doneproof.contract.yaml"
    if isinstance(cfg, dict) and isinstance(cfg.get("contract_path"), str) and cfg["contract_path"].strip():
        contract_rel = cfg["contract_path"]
    try:
        contract_candidate = (root / contract_rel).resolve()
        contract_candidate.relative_to(root)
    except (OSError, ValueError):
        contract_candidate = None
    if contract_candidate is not None and contract_candidate.is_file():
        result.append(contract_candidate)
    if isinstance(cfg, dict):
        oracle = cfg.get("oracle")
        if isinstance(oracle, dict):
            extra_rels: list[str] = []
            for rel in oracle.get("property_tests") or []:
                if isinstance(rel, str):
                    extra_rels.append(rel)
            inputs = oracle.get("inputs")
            if isinstance(inputs, str) and inputs:
                extra_rels.append(inputs)
            if oracle.get("mode") == "reference":
                ref = oracle.get("reference") or ""
                lhs = ref.rsplit(":", 1)[0] if ":" in str(ref) else str(ref)
                if lhs.endswith(".py") or "/" in lhs or "\\" in lhs:
                    extra_rels.append(lhs.replace("\\", "/"))
                elif lhs:
                    dotted = lhs.replace(".", "/")
                    extra_rels.extend([dotted + ".py", dotted + "/__init__.py"])
            for rel in extra_rels:
                try:
                    candidate = (root / rel).resolve()
                    candidate.relative_to(root)
                except (OSError, ValueError):
                    continue
                if candidate.is_file():
                    result.append(candidate)
    return sorted(set(result), key=lambda x: x.relative_to(root).as_posix())


def git_info(root: Path) -> dict[str, Any]:
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(root), capture_output=True, text=True, timeout=10
        )
        if head.returncode != 0:
            return {"commit": None, "dirty": None}
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=str(root), capture_output=True, text=True, timeout=10
        )
        return {"commit": head.stdout.strip(), "dirty": bool(status.stdout.strip())}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None}


@functools.lru_cache(maxsize=1)
def deps_hash() -> str:
    items = []
    for dist in importlib.metadata.distributions():
        try:
            items.append(f"{dist.metadata['Name']}=={dist.version}")
        except Exception:
            continue
    return sha256_text("\n".join(sorted(set(items))))


def env_info() -> dict[str, Any]:
    return {
        "os": platform.system().lower(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "deps_hash": deps_hash(),
    }


def base64_encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def base64_decode(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def rmtree_quiet(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
