from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .config import init_project, load_config, runs_dir
from .contract import contract_check, new_contract
from .errors import ConfigError, DoneProofError
from .mutation.operators import OPERATOR_INFO
from .report_html import render_html
from .report_sarif import render_sarif
from .util import dump_json
from .verify import verify_bundle


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(3, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="doneproof",
        description="DoneProof: executable completion proofs for AI coding agents. "
                    "Verdicts come from real test execution, mutation testing, oracles, hashes and claim checks — never from an LLM.",
    )
    parser.add_argument("--version", action="version", version=f"doneproof {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    p_init = sub.add_parser("init", help="Initialize .doneproof config, key and test baseline")
    p_init.add_argument("--lang", default="python", choices=["python", "javascript"], help="Project language: python or javascript (JS/TS)")
    p_init.add_argument("--force", action="store_true", help="Rewrite config and re-trust current tests/assets/config baseline (keeps existing signing key; needs human approval)")
    p_init.add_argument("--approved-by", default=None, help="Record the human approving --force (refused in agent environments unless run in a terminal)")

    p_contract = sub.add_parser("contract", help="Create and validate executable contracts")
    csub = p_contract.add_subparsers(dest="contract_command", required=True, metavar="ACTION")
    p_new = csub.add_parser("new", help="Draft a contract from a markdown issue")
    p_new.add_argument("--from", dest="from_file", required=True, help="Input issue markdown file")
    p_new.add_argument("--out", default="doneproof.contract.yaml", help="Output contract path")
    p_new.add_argument("--no-llm", action="store_true", help="Use the deterministic offline template only")
    p_new.add_argument("--no-network", action="store_true", help="Forbid network access (forces template)")
    p_check_c = csub.add_parser("check", help="Check every contract criterion has a collectible test_ref")
    p_check_c.add_argument("--format", choices=["json", "text"], default="json", help="Output format")

    p_check = sub.add_parser("check", help="Run tamper detection, tests, mutation testing, oracle, claim audit and stub hunter")
    p_check.add_argument(
        "--since", nargs="?", const="", default=None,
        help="Git ref for changed-line mutation scope (empty string disables diff restriction; "
             "bare --since is treated as empty, so PowerShell's dropped empty argument still works)",
    )
    p_check.add_argument("--quick", action="store_true", help="Tamper detection + tests + contract coverage + claim audit + stub hunter (no mutation/oracle)")
    p_check.add_argument("--max-mutants", type=int, default=None, help="Override mutation.max_mutants")
    p_check.add_argument("--jobs", type=int, default=None, help="Override mutation.jobs")
    p_check.add_argument("--format", choices=["json", "html", "sarif"], default="json", help="Report format written to stdout")
    p_check.add_argument("--agent-message", default=None, help="File containing the agent's final message to audit")
    p_check.add_argument("--no-network", action="store_true", help="Offline mode (no network calls are made by check)")
    p_check.add_argument(
        "--allow-partial-mutants", action="store_true",
        help="Accept a bounded run that hit --max-mutants / mutation.max_mutants as PASS (records a caveat) instead of REVIEW",
    )

    p_verify = sub.add_parser("verify", help="Verify a signed evidence bundle and replay its test command")
    p_verify.add_argument("bundle", help="Path to bundle.zip")
    p_verify.add_argument(
        "--pubkey", default=None,
        help="Pinned signer public key file (base64 raw, PEM or hex); without it the embedded key only proves integrity",
    )

    p_base = sub.add_parser("baseline", help="Manage the trusted test baseline")
    bsub = p_base.add_subparsers(dest="baseline_command", required=True, metavar="ACTION")
    p_bupdate = bsub.add_parser("update", help="Trust the current tests/assets/config as the new baseline (needs human approval; signing key unchanged)")
    p_bupdate.add_argument("--approved-by", default=None, help="Record the human approving this baseline update")

    p_approve = sub.add_parser("approve", help="Sign one equivalent_whitelist entry with an external approver key")
    p_approve.add_argument("--file", required=True, help="Mutant file path relative to project root")
    p_approve.add_argument("--line", type=int, required=True, help="Mutant line number")
    p_approve.add_argument("--op", required=True, choices=["AOR", "ROR", "COR", "LCR", "UOI", "SDL", "RVR", "CRR"], help="Mutant operator")
    p_approve.add_argument("--reason", required=True, help="Why the mutant is equivalent")
    p_approve.add_argument("--key", default=None, help="Approver private key path (default: DONEPROOF_APPROVER_KEY)")

    sub.add_parser("mcp", help="Run the stdio MCP server (tools: read-only doneproof_status and executing doneproof_check; no approve tool)")

    p_mut = sub.add_parser("mutation", help="Mutation testing utilities")
    msub = p_mut.add_subparsers(dest="mutation_command", required=True, metavar="ACTION")
    p_list = msub.add_parser("list", help="List the 8 mutation operators")
    p_list.add_argument("--format", choices=["text", "json"], default="text")

    p_report = sub.add_parser("report", help="Render an HTML report from a stored run")
    p_report.add_argument("--run", default=None, help="Run id (default: latest)")
    p_report.add_argument("--out", default="report.html", help="Output HTML path")

    p_ui = sub.add_parser("ui", help="Serve the local evidence-docket web UI (loopback by default)")
    p_ui.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    p_ui.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765; 0 picks a free port)")
    p_ui.add_argument("--no-open", action="store_true", help="Do not open the browser automatically")
    return parser


def _read_manifest(root: Path, run_id: str | None) -> tuple[Path, dict[str, Any]]:
    from .engine import latest_run_dir

    if run_id:
        run_dir = runs_dir(root) / run_id
        if not (run_dir / "manifest.json").is_file():
            raise ConfigError(f"run not found: {run_id}")
    else:
        run_dir = latest_run_dir(root)
        if run_dir is None:
            raise ConfigError("no runs found; run 'doneproof check' first")
    try:
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    except Exception as exc:
        raise ConfigError(f"cannot read manifest for run {run_dir.name}: {exc}") from exc
    return run_dir, manifest


def _print_json(obj: Any) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=True, indent=2) + "\n")


AGENT_ENV_MARKERS = (
    "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT", "AI_AGENT",
    "CURSOR_AGENT", "CURSOR_TRACE_ID", "CODEX_SANDBOX", "CODEX_THREAD_ID",
    "CODEX_SANDBOX_NETWORK_DISABLED", "AIDER_MODEL", "TRAE_AGENT", "TRAE_CLI",
    "TRAE_SESSION_ID", "GEMINI_CLI", "GEMINI_CLI_SESSION", "COPILOT_AGENT",
    "COPILOT_CLI", "GITHUB_COPILOT_AGENT", "WINDSURF_AGENT", "WINDSURF_SESSION",
    "CLINE_AGENT", "CLINE_TASK_ID", "OPENCODE", "AMP_CURRENT_THREAD_ID",
    "AUGMENT_AGENT", "DEVIN_AGENT", "GOOSE_AGENT",
)
AGENT_ENV_PREFIXES = (
    "CLAUDE_", "CURSOR_", "CODEX_", "TRAE_", "GEMINI_CLI", "COPILOT_",
    "WINDSURF_", "CLINE_", "AIDER_", "OPENCODE_", "AUGMENT_", "DEVIN_", "GOOSE_",
)


def in_agent_environment() -> bool:
    for key, value in os.environ.items():
        if not value:
            continue
        upper = key.upper()
        if upper in AGENT_ENV_MARKERS or upper.startswith(AGENT_ENV_PREFIXES):
            return True
    return False


def _human_approval(action: str, approved_by: str | None) -> str:
    """Require an interactive terminal confirmation or an explicit recorded human approver."""
    name = (approved_by or "").strip()
    if in_agent_environment():
        raise ConfigError(
            f"{action}: refused inside an agent environment; a human must run it in a separate terminal"
        )
    if name:
        return name
    if not sys.stdin.isatty():
        raise ConfigError(
            f"{action} needs human confirmation: run it in an interactive terminal or pass --approved-by <name>; "
            "non-interactive/agent execution is refused"
        )
    try:
        answer = input(f"{action} will trust the current tests, test assets and .doneproof/config.yaml. Type 'yes' to continue: ")
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer.strip().lower() not in {"yes", "y"}:
        raise ConfigError(f"{action} cancelled")
    return "interactive-tty"


def _cmd_init(args: argparse.Namespace) -> int:
    from .config import baseline_path, config_path

    root = Path.cwd()
    creates_trust = args.force or not baseline_path(root).exists() or not config_path(root).exists()
    approved_by = None
    if creates_trust:
        action = "doneproof init --force" if args.force else "doneproof init"
        approved_by = _human_approval(action, args.approved_by)
    result = init_project(root, lang=args.lang, force=args.force, approved_by=approved_by)
    _print_json({"schema": "doneproof/init@1", "approved_by": approved_by, **result})
    return 0


def _cmd_contract(args: argparse.Namespace) -> int:
    root = Path.cwd()
    from .config import config_path

    if config_path(root).is_file() and load_config(root).get("language") != "python":
        raise ConfigError("doneproof contracts are only supported for language: python")
    if args.contract_command == "new":
        contract, warning, llm_used = new_contract(
            root, Path(args.from_file), Path(args.out), no_llm=args.no_llm, offline=args.no_network,
        )
        if warning:
            print(f"doneproof: {warning}", file=sys.stderr)
        _print_json({
            "schema": "doneproof/contract-draft@1",
            "id": contract["id"],
            "out": str(Path(args.out)),
            "criteria": len(contract["criteria"]),
            "llm_used": llm_used,
        })
        return 0
    config = load_config(root)
    result = contract_check(root, config)
    if args.format == "json":
        _print_json(result)
    else:
        for crit in result["criteria"]:
            print(f"{crit['id']} {crit['status']} {crit['test_ref'] or '<missing>'} — {crit['reason']}")
    return 0 if result["ok"] else 1


def _cmd_check(args: argparse.Namespace) -> int:
    from .engine import _UNSET, public_manifest, run_check, verdict_exit_code

    root = Path.cwd()
    since = _UNSET if args.since is None else args.since
    manifest = run_check(
        root, since=since, quick=args.quick, max_mutants=args.max_mutants, jobs=args.jobs,
        agent_message_path=Path(args.agent_message) if args.agent_message else None,
        offline=args.no_network,
        allow_partial_mutants=bool(getattr(args, "allow_partial_mutants", False)),
    )
    public = public_manifest(manifest)
    if args.format == "json":
        _print_json(public)
    elif args.format == "html":
        sys.stdout.write(render_html(public))
    elif args.format == "sarif":
        _print_json(render_sarif(public))
    return verdict_exit_code(manifest["verdict"])


def _cmd_verify(args: argparse.Namespace) -> int:
    result = verify_bundle(Path(args.bundle), cwd=Path.cwd(), trusted_pubkey=args.pubkey)
    _print_json(result)
    if result["status"] not in {"VERIFIED", "VERIFIED_UNSIGNED"}:
        return 1
    if result.get("completion_verified"):
        return 0
    return 1 if result.get("verdict") == "FAIL" else 2


def _cmd_mcp(_args: argparse.Namespace) -> int:
    from .mcp_server import run_mcp

    run_mcp()
    return 0


def _cmd_baseline(args: argparse.Namespace) -> int:
    from .integrity import snapshot_baseline

    root = Path.cwd()
    load_config(root)
    approved_by = _human_approval("doneproof baseline update", args.approved_by)
    data = snapshot_baseline(root, approved_by=approved_by)
    print(json.dumps({
        "schema": "doneproof/baseline@3",
        "updated": True,
        "files": len(data["files"]),
        "baseline": ".doneproof/baseline.json",
        "config_pinned": bool((data.get("config") or {}).get("sha256")),
        "approved_by": approved_by,
    }, ensure_ascii=True, indent=2))
    return 0


def _cmd_approve(args: argparse.Namespace) -> int:
    from .signing import public_key_b64_from_private, sign_whitelist_entry

    key_path = args.key or os.environ.get("DONEPROOF_APPROVER_KEY")
    if not key_path:
        raise ConfigError("approve requires --key or DONEPROOF_APPROVER_KEY (path to the approver private key)")
    entry = {"file": args.file.replace("\\", "/"), "line": args.line, "op": args.op, "reason": args.reason}
    entry["approval"] = sign_whitelist_entry(entry, key_path)
    _print_json({
        "schema": "doneproof/whitelist-approval@1",
        "entry": entry,
        "approver_public_key": public_key_b64_from_private(key_path),
    })
    return 0


def _cmd_mutation(args: argparse.Namespace) -> int:
    if args.mutation_command == "list":
        items = [{"code": code, **info} for code, info in OPERATOR_INFO.items()]
        if args.format == "json":
            _print_json(items)
        else:
            for item in items:
                print(f"{item['code']}  {item['name']:<36} {item['example']}")
        return 0
    return 3


def _cmd_report(args: argparse.Namespace) -> int:
    root = Path.cwd()
    run_dir, manifest = _read_manifest(root, args.run)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_html(manifest), encoding="utf-8", newline="\n")
    _print_json({"schema": "doneproof/report@1", "run_id": manifest.get("run_id"), "out": str(out_path), "verdict": manifest.get("verdict")})
    return 0


def _cmd_ui(args: argparse.Namespace) -> int:
    import webbrowser

    from .ui import create_server

    if not 0 <= args.port <= 65535:
        raise ConfigError("--port must be between 0 and 65535")
    root = Path.cwd().resolve()
    try:
        server = create_server(root, args.host, args.port)
    except OSError as exc:
        raise ConfigError(f"cannot bind UI server on {args.host}:{args.port}: {exc}") from exc
    host, port = server.server_address[0], server.server_address[1]
    shown_host = "127.0.0.1" if host in {"0.0.0.0", "::", ""} else host
    url = f"http://{shown_host}:{port}/"
    print(f"DoneProof UI: {url} (project: {root})", flush=True)
    print("Press Ctrl+C to stop. The server only listens on the address above and validates a per-session token for actions.", flush=True)
    if not args.no_open:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding=stream.encoding or "utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            return _cmd_init(args)
        if args.command == "contract":
            return _cmd_contract(args)
        if args.command == "check":
            return _cmd_check(args)
        if args.command == "verify":
            return _cmd_verify(args)
        if args.command == "baseline":
            return _cmd_baseline(args)
        if args.command == "approve":
            return _cmd_approve(args)
        if args.command == "mcp":
            return _cmd_mcp(args)
        if args.command == "mutation":
            return _cmd_mutation(args)
        if args.command == "report":
            return _cmd_report(args)
        if args.command == "ui":
            return _cmd_ui(args)
        parser.error(f"unknown command: {args.command}")
        return 3
    except DoneProofError as exc:
        print(f"doneproof: error: {exc}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("doneproof: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
