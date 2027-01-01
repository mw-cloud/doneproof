from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .util import JS_SOURCE_SUFFIXES, active_language

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def changed_lines(root: Path, since: str | None, config: dict[str, Any] | None = None) -> dict[str, set[int]] | None:
    """Return {relative_posix_path: changed_line_numbers} for files changed since a git ref.

    ``None`` or an empty string means "no diff restriction" (mutate all source).
    """
    if not since:
        return None
    try:
        probe = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=str(root), capture_output=True, text=True, timeout=15,
        )
    except OSError as exc:
        raise ConfigError(f"git is required for --since: {exc}") from exc
    if probe.returncode != 0 or probe.stdout.strip() != "true":
        raise ConfigError(f"--since {since!r} requires a git repository at {root}")
    proc = subprocess.run(
        ["git", "diff", "--no-color", "--unified=0", since, "--", "."],
        cwd=str(root), capture_output=True, timeout=30,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ConfigError(f"git diff --since {since!r} failed: {err}")
    diff = proc.stdout.decode("utf-8", errors="replace")
    result: dict[str, set[int]] = {}
    current: str | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            if target.startswith("b/"):
                current = target[2:]
            else:
                current = None
            continue
        match = HUNK_RE.match(line)
        if match and current:
            start = int(match.group(1))
            count = int(match.group(2)) if match.group(2) is not None else 1
            if count > 0:
                result.setdefault(current, set()).update(range(start, start + count))
    # Untracked source/test files are new work too; treat every line as changed.
    language = active_language(config)
    suffix_ok = (lambda rel: rel.endswith(tuple(JS_SOURCE_SUFFIXES))) if language == "javascript" else (lambda rel: rel.endswith(".py"))
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=str(root), capture_output=True, timeout=15,
    )
    if untracked.returncode == 0:
        for rel in untracked.stdout.decode("utf-8", errors="replace").splitlines():
            if not suffix_ok(rel):
                continue
            p = root / rel
            if p.is_file():
                try:
                    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
                except OSError:
                    continue
                result[rel] = set(range(1, len(lines) + 1))
    return result
