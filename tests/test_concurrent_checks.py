from __future__ import annotations

import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from doneproof.engine import run_check
from doneproof.integrity import snapshot_baseline
from tests.conftest import ROOT


def test_two_concurrent_full_checks_do_not_interfere(tmp_path: Path) -> None:
    copies = []
    for name in ("a", "b"):
        dest = tmp_path / name
        shutil.copytree(ROOT / "examples" / "hollow_test", dest)
        snapshot_baseline(dest, approved_by="test-copy")
        copies.append(dest)
    barrier = threading.Barrier(2)

    def worker(project: Path):
        barrier.wait(timeout=30)
        return run_check(project, since="", quick=False, jobs=2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, copies))
    for result in results:
        assert result["tests"]["collect_errors"] == []
        assert result["tests"]["passed"] == 2
        assert result["mutants"]["total"] == 23
        assert result["mutants"]["survived"] == 16
        assert result["verdict"] == "FAIL"
    # Each copy still has its own clean checkout; mutation workspaces were deleted.
    assert not [p for p in Path(tmp_path).rglob("doneproof-mut-*")]
