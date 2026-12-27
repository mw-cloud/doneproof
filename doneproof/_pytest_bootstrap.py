"""Run pytest with DoneProof's package ahead of project cwd so a project cannot shadow pytest/plugins."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def _norm(path: str) -> str:
    try:
        return os.path.realpath(path)
    except OSError:
        return path


def main() -> int:
    package_root = Path(__file__).resolve().parent.parent
    package_root_norm = _norm(str(package_root))
    cwd = _norm(os.getcwd())
    # Import pytest without cwd on sys.path: a project pytest.py or _pytest/ package must not win.
    sys.path[:] = [p for p in sys.path if p not in ("", ".") and _norm(p) != cwd]
    import pytest

    rest = [p for p in sys.path if _norm(p) not in {package_root_norm, cwd}]
    # Package root first so doneproof._pytest_plugin is ours; cwd last for project imports.
    sys.path[:] = [str(package_root), *rest, cwd]
    return int(pytest.main(sys.argv[1:]))


if __name__ == "__main__":
    raise SystemExit(main())
