from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import config_path, runs_dir
from .errors import DoneProofError
from .util import dump_json


def _latest_summary(root: Path) -> dict[str, Any]:
    from .engine import latest_run_dir

    root = root.resolve()
    latest = latest_run_dir(root)
    if latest is None:
        return {
            "schema": "doneproof/status@1",
            "root": str(root),
            "initialized": config_path(root).is_file(),
            "latest_run": None,
        }
    manifest = json.loads((latest / "manifest.json").read_text(encoding="utf-8"))
    tests = manifest.get("tests", {})
    mutants = manifest.get("mutants", {})
    return {
        "schema": "doneproof/status@1",
        "root": str(root),
        "initialized": True,
        "latest_run": {
            "run_id": manifest.get("run_id"),
            "generated_at": manifest.get("generated_at"),
            "quick": manifest.get("quick"),
            "verdict": manifest.get("verdict"),
            "reasons": manifest.get("reasons", []),
            "tests": {k: tests.get(k) for k in ("passed", "failed", "skipped", "tamper")},
            "mkr": mutants.get("mkr"),
            "survivors": mutants.get("survived"),
            "unsupported_claims": [c for c in manifest.get("claims", []) if not c.get("supported")],
            "stubs": manifest.get("stubs", []),
            "bundle": str(latest / "bundle.zip"),
        },
    }


def _run_check_tool(
    root: str | None = None,
    since: str | None = None,
    quick: bool = False,
    max_mutants: int | None = None,
) -> dict[str, Any]:
    from .engine import _UNSET, public_manifest, run_check

    project = Path(root).resolve() if root else Path.cwd()
    try:
        manifest = run_check(
            project,
            since=_UNSET if since is None else since,
            quick=quick,
            max_mutants=max_mutants,
        )
        return public_manifest(manifest)
    except DoneProofError as exc:
        return {"schema": "doneproof/error@1", "error": str(exc), "kind": "config_or_environment"}
    except Exception as exc:
        return {"schema": "doneproof/error@1", "error": f"{type(exc).__name__}: {exc}", "kind": "execution_error"}


def run_mcp() -> None:
    try:
        from mcp.server.mcpserver import MCPServer
    except Exception as exc:  # pragma: no cover
        raise DoneProofError(f"MCP support requires the 'mcp' package: {exc}") from exc

    server = MCPServer(
        name="doneproof",
        version="0.1.0",
        instructions=(
            "DoneProof verifies completion claims with executed evidence. Read-only status is available via "
            "doneproof_status; doneproof_check runs a real check and returns evidence. There is intentionally "
            "no approve tool: DoneProof never approves its own verdict."
        ),
    )

    @server.tool(name="doneproof_status")
    def doneproof_status(root: str | None = None) -> str:
        """Read the latest DoneProof verdict and evidence summary for a project (read-only)."""
        try:
            project = Path(root).resolve() if root else Path.cwd()
            return dump_json(_latest_summary(project))
        except Exception as exc:
            return dump_json({"schema": "doneproof/error@1", "error": str(exc)})

    @server.tool(name="doneproof_check")
    def doneproof_check(
        root: str | None = None,
        since: str | None = None,
        quick: bool = False,
        max_mutants: int | None = None,
    ) -> str:
        """Run real DoneProof checks (tests, tamper detection, mutation, contract, claims, stubs). Writes run artifacts/caches under the project; returns JSON evidence."""
        return dump_json(_run_check_tool(root=root, since=since, quick=quick, max_mutants=max_mutants))

    server.run(transport="stdio")
