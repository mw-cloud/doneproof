from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .. import __version__
from ..config import doneproof_dir
from ..errors import ConfigError
from ..runner import build_test_argv, execute_argv, inherited_pytest_config, project_uses_hypothesis
from ..signing import verify_whitelist_approval, whitelist_approver_keys
from ..util import (
    HIDDEN_DIRS,
    active_language,
    atomic_write_text,
    build_env,
    dump_json,
    production_source_files,
    sha256_file,
    sha256_text,
    test_files,
)
from .js_ops import generate_js_mutants
from .operators import Mutant, generate_mutants


def _empty_report(reason: str, skipped: bool = True) -> dict[str, Any]:
    return {
        "enabled": True,
        "skipped": skipped,
        "skip_reason": reason,
        "total": 0, "killed": 0, "survived": 0, "equivalent": 0, "invalid": 0,
        "mkr": None, "survivors": [], "equivalent_mutants": [], "cache_hits": 0,
        "skipped_by_limit": 0, "duration_ms": 0, "operators": [], "files": [], "parse_errors": [],
        "unapproved_whitelist": [],
    }


def _whitelist_map(config: dict[str, Any]) -> list[dict[str, Any]]:
    return list(config["mutation"].get("equivalent_whitelist", []))


def _match_whitelist(mutant: Mutant, whitelist: list[dict[str, Any]]) -> dict[str, Any] | None:
    for entry in whitelist:
        if entry["file"] == mutant.file and entry["line"] == mutant.line and entry["op"] == mutant.op:
            return entry
    return None


MUTATION_CACHE_VERSION = "3"


def _project_fingerprint(root: Path, config: dict[str, Any]) -> str:
    # Bump MUTATION_CACHE_VERSION whenever mutation execution semantics change;
    # version 2 invalidated entries produced by the non-isolated per-thread workspaces;
    # version 3 invalidates entries written before mutant pytest runs were confined with
    # --confcutdir (unconfined collection races produced spurious kills).
    h_parts: list[str] = [
        f"cache-version:{MUTATION_CACHE_VERSION}",
        f"dp-version:{__version__}",
        f"language:{active_language(config)}",
        config["test_command"],
    ]
    for path in production_source_files(root, tuple(config["mutation"].get("exclude", [])), config=config):
        h_parts.append("P:" + path.relative_to(root).as_posix() + ":" + sha256_file(path))
    for path in test_files(root, config):
        h_parts.append("T:" + path.relative_to(root).as_posix() + ":" + sha256_file(path))
    return sha256_text("\n".join(sorted(h_parts)))


def _cache_key(project_fp: str, mutant: Mutant) -> str:
    return hashlib_key(f"{project_fp}|{mutant.file}|{mutant.op}|{mutant.line}|{mutant.col}|{sha256_text(mutant.source)}")


def hashlib_key(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_cache(root: Path) -> dict[str, str]:
    path = doneproof_dir(root) / "cache" / "mutations.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_cache(root: Path, cache: dict[str, str]) -> None:
    path = doneproof_dir(root) / "cache" / "mutations.json"
    items = list(cache.items())
    if len(items) > 20000:
        cache = dict(items[-20000:])
    try:
        atomic_write_text(path, dump_json(cache) + "\n")
    except OSError:
        pass


def _make_copy_ignore(exclude_dirs: tuple[str, ...]):
    def _ignore(_dir: str, names: list[str]) -> set[str]:
        ignored = set()
        for name in names:
            if name in HIDDEN_DIRS or name in exclude_dirs or name in {".doneproof", "__pycache__", ".pytest_cache", ".hypothesis", ".coverage", "htmlcov"}:
                ignored.add(name)
            elif name.endswith((".pyc", ".pyo")):
                ignored.add(name)
        return ignored

    return _ignore


def run_mutation(
    root: Path,
    config: dict[str, Any],
    changed_lines: dict[str, set[int]] | None,
    max_mutants: int | None = None,
    jobs: int | None = None,
    exclude_files: set[str] | None = None,
    offline: bool = False,
) -> dict[str, Any]:
    started = time.monotonic()
    root = root.resolve()
    mut_cfg = config["mutation"]
    operators = list(mut_cfg["operators"])
    limit = int(max_mutants if max_mutants is not None else mut_cfg["max_mutants"])
    if limit <= 0:
        raise ConfigError("--max-mutants must be positive")
    workers = int(jobs if jobs is not None else mut_cfg["jobs"])
    if workers <= 0:
        raise ConfigError("--jobs must be positive")
    exclude_dirs = tuple(mut_cfg.get("exclude", []))
    excluded_files = {p.replace("\\", "/") for p in (exclude_files or set())}
    language = active_language(config)
    generate = generate_mutants if language == "python" else generate_js_mutants
    unparsable_message = "not parseable as Python" if language == "python" else "not tokenisable as JavaScript/TypeScript"

    all_mutants: list[Mutant] = []
    invalid = 0
    candidates_total = 0
    files_scanned: list[str] = []
    skipped_by_limit = 0
    parse_errors: list[dict[str, str]] = []
    for path in production_source_files(root, exclude_dirs, config=config):
        rel = path.relative_to(root).as_posix()
        if rel in excluded_files:
            continue
        if changed_lines is not None:
            lines = changed_lines.get(rel)
            if not lines:
                continue
        else:
            lines = None
        try:
            source = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            files_scanned.append(rel)
            parse_errors.append({"file": rel, "error": f"unreadable: {exc}"})
            continue
        remaining = max(0, limit - len(all_mutants))
        file_mutants, stats = generate(rel, source, operators, lines, limit=remaining)
        candidates_total += stats["candidates"]
        if stats["candidates"] > 0:
            files_scanned.append(rel)
        if stats["parse_error"]:
            if rel not in files_scanned:
                files_scanned.append(rel)
            parse_errors.append({"file": rel, "error": unparsable_message})
            continue
        invalid += stats["invalid"]
        all_mutants.extend(file_mutants)
        skipped_by_limit += max(0, stats["candidates"] - len(file_mutants) - stats["invalid"])

    whitelist = _whitelist_map(config)
    approver_keys = whitelist_approver_keys(config)
    unapproved_whitelist: list[dict[str, Any]] = []
    for mutant in all_mutants:
        entry = _match_whitelist(mutant, whitelist)
        if entry is not None:
            mutant.status = "equivalent"
            mutant.detail = entry["reason"]
            approved = verify_whitelist_approval(entry, approver_keys)
            mutant.extra["approved"] = approved
            if not approved:
                unapproved_whitelist.append({**mutant.public(), "reason": entry["reason"]})

    to_run = [m for m in all_mutants if m.status == "pending"]
    disable_hypothesis = language == "python" and not project_uses_hypothesis(root, config)
    ancestor_cfg = inherited_pytest_config(root) if language == "python" else None
    replay_config_args = ["-c", str(ancestor_cfg)] if ancestor_cfg is not None else None
    project_fp = _project_fingerprint(root, config) if to_run else ""
    cache = _load_cache(root) if to_run else {}
    runnable: list[Mutant] = []
    new_cache_entries: dict[str, str] = {}
    for mutant in to_run:
        key = _cache_key(project_fp, mutant)
        cached = cache.get(key)
        if cached in {"killed", "survived"}:
            mutant.status = cached
            mutant.cached = True
            mutant.detail = "cache"
        else:
            runnable.append(mutant)

    def execute_one(mutant: Mutant) -> tuple[Mutant, str, str]:
        # Every mutant gets its own fresh copy of the repository. Reusing a workspace
        # would let an earlier mutant's changed source leak into the next test run.
        tmp = Path(tempfile.mkdtemp(prefix="doneproof-mut-")).resolve()
        try:
            ws = tmp / "repo"
            shutil.copytree(root, ws, ignore=_make_copy_ignore(exclude_dirs))
            target = ws / mutant.file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(mutant.source, encoding="utf-8", newline="\n")
            report_path = ws / ".doneproof-mut-report.json"
            extra_args = list(replay_config_args) if replay_config_args else []
            if language == "python":
                # Keep pytest from walking above the mutant copy. With an inherited ancestor
                # config (`-c`) pytest may scan the shared parent (the OS temp root), where
                # sibling mutant copies are being deleted concurrently; that races into
                # "FileNotFoundError ... Interrupted: 1 error during collection" (exit 2) and
                # would be misread as a kill. confcutdir bounds conftest/rootdir discovery;
                # no:cacheprovider avoids sharing a .pytest_cache between concurrent mutants.
                extra_args += ["--confcutdir", str(ws), "-p", "no:cacheprovider"]
            argv = build_test_argv(
                config["test_command"], report_path, extra_args=extra_args or None,
                root=ws, disable_hypothesis=disable_hypothesis, language=language,
            )
            env = build_env(ws, extra_pythonpath=[ws], offline=offline)
            res = execute_argv(argv, ws, report_path, timeout_ms=int(mut_cfg["timeout_ms"]), env=env)
            if res["timed_out"]:
                return mutant, "killed", f"timeout after {mut_cfg['timeout_ms']}ms (counted as kill)"
            if res["exit_code"] != 0:
                return mutant, "killed", f"test command exited {res['exit_code']}"
            return mutant, "survived", "test command exited 0"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    if runnable:
        max_workers = max(1, min(workers, len(runnable), 32))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(execute_one, m) for m in runnable]
            for future in futures:
                mutant, status, detail = future.result()
                mutant.status = status
                mutant.detail = detail
                new_cache_entries[_cache_key(project_fp, mutant)] = status

    if new_cache_entries:
        cache.update(new_cache_entries)
        _save_cache(root, cache)

    killed = sum(1 for m in all_mutants if m.status == "killed")
    survived_list = [m for m in all_mutants if m.status == "survived"]
    equivalent_list = [m for m in all_mutants if m.status == "equivalent"]
    total = len(all_mutants) + invalid
    denominator = total - len(equivalent_list) - invalid
    mkr = round(killed / denominator, 4) if denominator > 0 else 1.0
    duration_ms = int((time.monotonic() - started) * 1000)
    return {
        "enabled": True,
        "skipped": False,
        "skip_reason": None,
        "total": total,
        "killed": killed,
        "survived": len(survived_list),
        "equivalent": len(equivalent_list),
        "invalid": invalid,
        "mkr": mkr,
        "survivors": [m.public() for m in survived_list],
        "equivalent_mutants": [
            {**m.public(), "reason": m.detail, "approved": bool(m.extra.get("approved"))}
            for m in equivalent_list
        ],
        "unapproved_whitelist": unapproved_whitelist,
        "cache_hits": sum(1 for m in all_mutants if m.cached),
        "timeout_kills": sum(1 for m in all_mutants if m.status == "killed" and m.detail.startswith("timeout after")),
        "skipped_by_limit": skipped_by_limit,
        "duration_ms": duration_ms,
        "operators": operators,
        "files": files_scanned,
        "candidates": candidates_total,
        "complete": skipped_by_limit == 0,
        "parse_errors": parse_errors,
    }
