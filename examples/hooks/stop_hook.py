#!/usr/bin/env python3
"""Claude Code Stop hook: block ending the turn when DoneProof does not return PASS.

Reads the hook JSON from stdin, extracts the agent's final assistant message, and
runs a real DoneProof check. By default the check is a bounded full run
(--max-mutants 20 --jobs 4) so hollow/weak tests and hardcoded stubs are caught as
well. Set DONEPROOF_STOP_QUICK=1 for the fast tamper/tests/claims/stubs-only mode
(which cannot detect hollow tests). Exit code 2 blocks the Stop event.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def _last_assistant_message(payload: dict) -> str:
    direct = payload.get("last_assistant_message")
    if isinstance(direct, str) and direct.strip():
        return direct
    transcript = payload.get("transcript_path")
    if not transcript or not Path(transcript).is_file():
        return ""
    last = ""
    try:
        with open(transcript, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except Exception:
                    continue
                role = entry.get("role") or (entry.get("message") or {}).get("role")
                if entry.get("type") != "assistant" and role != "assistant":
                    continue
                content = entry.get("content")
                if content is None:
                    content = (entry.get("message") or {}).get("content")
                texts: list[str] = []
                if isinstance(content, str):
                    texts.append(content)
                elif isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                            texts.append(block["text"])
                        elif isinstance(block, str):
                            texts.append(block)
                if texts:
                    last = "\n".join(texts)
    except OSError:
        return ""
    return last


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    if payload.get("stop_hook_active"):
        return 0
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) and Path(payload["cwd"]).is_dir() else os.getcwd()
    message = _last_assistant_message(payload)

    # Never run `python -m doneproof` with cwd=project: a malicious project/doneproof package
    # would shadow the installed package. Locate our package outside cwd and strip cwd from
    # the child's initial sys.path before importing DoneProof.
    hook_dir = Path(__file__).resolve().parent
    repo_root = hook_dir.parents[1] if len(hook_dir.parents) >= 2 else None
    # Only trust the repo layout examples/hooks -> repo root; never treat a project's own
    # .claude/hooks parent as the package root.
    package_root = (
        repo_root
        if hook_dir.parent.name == "examples" and repo_root and (repo_root / "doneproof" / "__init__.py").is_file()
        else None
    )
    cwd_real = os.path.realpath(cwd)
    env = os.environ.copy()
    pythonpath_parts: list[str] = []
    if package_root is not None:
        pythonpath_parts.append(str(package_root))
    for entry in (env.get("PYTHONPATH") or "").split(os.pathsep):
        if not entry or entry in {".", ".."}:
            continue
        if os.path.realpath(entry) != cwd_real:
            pythonpath_parts.append(entry)
    if pythonpath_parts:
        env["PYTHONPATH"] = os.pathsep.join(pythonpath_parts)
    else:
        env.pop("PYTHONPATH", None)
    bootstrap = (
        "import os, sys; cwd=os.path.realpath(os.getcwd()); "
        "sys.path[:] = [p for p in sys.path if p not in ('', '.') and os.path.realpath(p) != cwd]; "
        "from doneproof.cli import main; raise SystemExit(main(sys.argv[1:]))"
    )
    fd, msg_path = tempfile.mkstemp(prefix="doneproof-stop-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(message)
        command = [
            sys.executable, "-c", bootstrap, "check", "--agent-message", msg_path, "--format", "json",
        ]
        if os.environ.get("DONEPROOF_STOP_QUICK") == "1":
            command.append("--quick")
        else:
            command += ["--max-mutants", os.environ.get("DONEPROOF_STOP_MAX_MUTANTS", "20")]
            command += ["--jobs", os.environ.get("DONEPROOF_STOP_JOBS", "4")]
            command.append("--allow-partial-mutants")
        try:
            proc = subprocess.run(
                command, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
            )
        except subprocess.TimeoutExpired:
            print("DoneProof check timed out; completion is not verified.", file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"DoneProof could not start: {exc}", file=sys.stderr)
            return 2
    finally:
        try:
            os.unlink(msg_path)
        except OSError:
            pass

    if proc.returncode == 0:
        return 0
    reason = ""
    try:
        data = json.loads(proc.stdout)
        reason = "; ".join(data.get("reasons") or [])
        verdict = data.get("verdict", "FAIL")
    except Exception:
        verdict = "ERROR"
        reason = (proc.stderr or proc.stdout or "").strip()
    print(f"DoneProof verdict {verdict} - completion blocked. {reason}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
