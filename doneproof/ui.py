"""Local evidence-docket web UI for DoneProof (stdlib only)."""

from __future__ import annotations

import json
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .config import config_path, runs_dir
from .errors import DoneProofError
from .report_html import render_html

RUN_ID_RE = re.compile(r"^[0-9A-Za-z]{1,40}$")
MAX_BODY = 64 * 1024


def _read_manifest(run_dir: Path) -> dict[str, Any] | None:
    path = run_dir / "manifest.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def list_runs(root: Path, limit: int = 30) -> list[dict[str, Any]]:
    directory = runs_dir(root)
    if not directory.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for run_dir in sorted((p for p in directory.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True):
        manifest = _read_manifest(run_dir)
        if manifest is None:
            continue
        tests = manifest.get("tests") or {}
        mutants = manifest.get("mutants") or {}
        items.append({
            "run_id": manifest.get("run_id", run_dir.name),
            "generated_at": manifest.get("generated_at"),
            "verdict": manifest.get("verdict"),
            "quick": bool(manifest.get("quick")),
            "mkr": mutants.get("mkr"),
            "tests_passed": tests.get("passed"),
            "bundle": (run_dir / "bundle.zip").is_file(),
        })
        if len(items) >= limit:
            break
    return items


def _resolve_run_dir(root: Path, run_id: str | None) -> Path:
    directory = runs_dir(root)
    if run_id:
        if not RUN_ID_RE.match(run_id):
            raise ValueError("invalid run id")
        run_dir = directory / run_id
        if not (run_dir / "manifest.json").is_file():
            raise FileNotFoundError(run_id)
        return run_dir
    if not directory.is_dir():
        raise FileNotFoundError("no runs")
    for candidate in sorted((p for p in directory.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True):
        if (candidate / "manifest.json").is_file():
            return candidate
    raise FileNotFoundError("no runs")


def status_payload(root: Path) -> dict[str, Any]:
    root = root.resolve()
    try:
        latest = _read_manifest(_resolve_run_dir(root, None))
    except FileNotFoundError:
        latest = None
    return {
        "schema": "doneproof/ui-status@1",
        "project": root.name,
        "root": str(root),
        "initialized": config_path(root).is_file(),
        "runs": list_runs(root),
        "latest": latest,
    }


def run_from_api(root: Path, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Execute a real check or bundle verification from validated UI fields."""
    from .engine import run_check
    from .verify import verify_bundle

    action = payload.get("action", "check")
    if action == "check":
        mode = payload.get("mode", "quick")
        if mode not in {"quick", "full"}:
            return 400, {"error": "mode must be 'quick' or 'full'"}
        message = payload.get("agent_message", "")
        if not isinstance(message, str):
            return 400, {"error": "agent_message must be text"}
        if len(message) > 10000:
            return 400, {"error": "agent_message is limited to 10000 characters"}
        max_mutants = payload.get("max_mutants")
        if max_mutants is not None:
            if not isinstance(max_mutants, int) or isinstance(max_mutants, bool) or not 1 <= max_mutants <= 2000:
                return 400, {"error": "max_mutants must be an integer between 1 and 2000"}
        result = run_check(
            root, quick=(mode == "quick"), max_mutants=max_mutants,
            agent_message_text=message if message.strip() else None,
        )
        return 200, {"ok": True, "manifest": result, "verify": None}
    if action == "verify":
        run_id = payload.get("run")
        try:
            run_dir = _resolve_run_dir(root, str(run_id) if run_id else None)
        except ValueError as exc:
            return 400, {"error": str(exc)}
        except FileNotFoundError:
            return 404, {"error": "run not found"}
        bundle = run_dir / "bundle.zip"
        if not bundle.is_file():
            return 404, {"error": "this run has no bundle.zip"}
        verification = verify_bundle(bundle, cwd=root, replay=True)
        return 200, {"ok": True, "run_id": run_dir.name, "verify": verification}
    return 400, {"error": "unknown action"}


class _Handler(BaseHTTPRequestHandler):
    server_version = "DoneProofUI/0.1"

    def log_message(self, *args: object) -> None:
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=True).encode("utf-8"), "application/json; charset=utf-8")

    def _root(self) -> Path:
        return self.server.project_root  # type: ignore[attr-defined]

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        root = self._root()
        if parsed.path in {"/", "/index.html"}:
            html = PAGE.replace("__TOKEN__", self.server.token).encode("utf-8")  # type: ignore[attr-defined]
            self._send(200, html, "text/html; charset=utf-8")
            return
        if parsed.path == "/api/status":
            self._json(200, status_payload(root))
            return
        if parsed.path in {"/api/run", "/api/report"}:
            run_id = (parse_qs(parsed.query).get("run") or [None])[0]
            try:
                manifest = _read_manifest(_resolve_run_dir(root, run_id))
            except (ValueError, FileNotFoundError) as exc:
                self._json(400 if isinstance(exc, ValueError) else 404, {"error": str(exc)})
                return
            if manifest is None:
                self._json(500, {"error": "manifest is unreadable"})
                return
            if parsed.path == "/api/run":
                self._json(200, {"manifest": manifest})
            else:
                self._send(200, render_html(manifest).encode("utf-8"), "text/html; charset=utf-8")
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        root = self._root()
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        body = b""
        if 0 <= length <= MAX_BODY:
            # Drain the request body before any early error response; closing a socket
            # with unread bytes makes Windows clients raise ConnectionAbortedError.
            body = self.rfile.read(length)
        elif length > MAX_BODY:
            remaining = min(length, 4 * 1024 * 1024)
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
            self.close_connection = True
        else:
            self.close_connection = True
        if parsed.path != "/api/check":
            self._json(404, {"error": "not found"})
            return
        token = self.headers.get("X-DoneProof-Token", "")
        try:
            token_ok = secrets.compare_digest(token.encode("utf-8"), self.server.token.encode("ascii"))  # type: ignore[attr-defined]
        except Exception:
            token_ok = False
        if not token_ok:
            self._json(403, {"error": "missing or invalid UI token; reload the page"})
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._json(415, {"error": "Content-Type must be application/json"})
            return
        if length < 0 or length > MAX_BODY:
            self._json(413, {"error": "request body too large"})
            return
        try:
            payload = json.loads(body.decode("utf-8") or "{}")
        except Exception:
            self._json(400, {"error": "invalid JSON body"})
            return
        if not isinstance(payload, dict):
            self._json(400, {"error": "JSON body must be an object"})
            return
        if not self.server.action_lock.acquire(blocking=False):  # type: ignore[attr-defined]
            self._json(409, {"error": "another check or verification is already running"})
            return
        try:
            status, body = run_from_api(root, payload)
        except DoneProofError as exc:
            status, body = 500, {"error": str(exc)}
        except Exception as exc:  # keep the local server responsive on unexpected failures
            status, body = 500, {"error": f"internal error: {type(exc).__name__}: {exc}"}
        finally:
            self.server.action_lock.release()  # type: ignore[attr-defined]
        self._json(status, body)


class UIServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, root: Path, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.project_root = root.resolve()
        self.token = secrets.token_urlsafe(24)
        self.action_lock = threading.Lock()
        super().__init__((host, port), _Handler)


def create_server(root: Path, host: str = "127.0.0.1", port: int = 8765) -> UIServer:
    return UIServer(root, host, port)


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="dp-token" content="__TOKEN__">
<title>DoneProof — evidence docket</title>
<style>
:root{
  --paper:#e8edf2; --sheet:#fbfcfd; --ink:#101720; --muted:#526173; --faint:#7a8796;
  --rule:#c3cdd8; --rule-strong:#8c99a8; --cobalt:#1d3fd8; --cobalt-dark:#1530a8;
  --pass:#0c6b4a; --pass-tint:#dff1e8; --fail:#b3122b; --fail-tint:#fae4e8;
  --review:#94570a; --review-tint:#f9eed8; --neutral-tint:#e7ecf1;
  --display:"Bahnschrift","DIN Alternate","Arial Narrow","Segoe UI",sans-serif;
  --body:"Segoe UI","Helvetica Neue",Arial,sans-serif;
  --mono:"Cascadia Mono","Consolas","Courier New",monospace;
  --radius:2px;
}
*{box-sizing:border-box}
html{background:var(--paper); color:var(--ink); font-family:var(--body); font-size:16px; line-height:1.5}
body{margin:0; min-height:100vh; background:var(--paper)}
button,textarea{font:inherit; color:inherit}
.mono{font-family:var(--mono)}
[hidden]{display:none !important}
:focus-visible{outline:3px solid var(--cobalt); outline-offset:2px}
.masthead{display:flex; align-items:center; gap:1.25rem; flex-wrap:wrap; padding:.9rem clamp(1rem,3vw,2.5rem); background:var(--ink); color:#f3f6f9; border-bottom:4px solid var(--cobalt)}
.brand{display:flex; align-items:center; gap:.65rem}
.logo-mark{display:inline-grid; place-items:center; width:2rem; height:2rem; border:2px solid #f3f6f9; font-family:var(--display); font-weight:700; font-size:.85rem; letter-spacing:.04em}
.brand h1{margin:0; font-family:var(--display); font-size:1.55rem; font-weight:700; letter-spacing:.01em; line-height:1}
.project-line{display:flex; align-items:baseline; gap:.55rem; flex-wrap:wrap; margin-right:auto; min-width:0}
.project-label{font-size:.78rem; letter-spacing:.08em; text-transform:uppercase; color:#a9b7c6}
#project-name{font-family:var(--display); font-size:1.05rem; font-weight:600}
#project-root{font-size:.78rem; color:#94a3b4; overflow-wrap:anywhere}
.mast-right{display:flex; align-items:center; gap:.75rem; font-size:.78rem}
.local-badge{border:1px solid #6c7c8e; padding:.12rem .45rem; letter-spacing:.06em; text-transform:uppercase; font-size:.68rem}
#top-run{color:#a9b7c6}
main{max-width:1180px; margin:0 auto; padding:clamp(1rem,2.5vw,2rem) clamp(1rem,3vw,2.5rem) 2rem}
.command-deck{background:var(--sheet); border:1px solid var(--rule); border-top:4px solid var(--ink); padding:1rem 1.25rem 1.15rem; display:grid; grid-template-columns:minmax(0,1.35fr) minmax(260px,.65fr); gap:1.25rem 1.75rem; align-items:end}
.claim-field label{display:block; font-family:var(--display); font-weight:600; font-size:.95rem; margin-bottom:.35rem}
.claim-field label span{font-family:var(--body); font-weight:400; color:var(--muted); font-size:.82rem; margin-left:.3rem}
textarea{width:100%; resize:vertical; min-height:3.4rem; padding:.55rem .65rem; border:1px solid var(--rule-strong); border-radius:var(--radius); background:#fff; line-height:1.4}
textarea::placeholder{color:var(--faint)}
.deck-actions{display:flex; flex-wrap:wrap; gap:.6rem; align-items:center}
.deck-hint{flex-basis:100%; margin:0; font-size:.8rem; color:var(--muted); max-width:46ch}
.btn{appearance:none; border-radius:var(--radius); border:2px solid var(--ink); padding:.62rem 1.05rem; font-family:var(--display); font-weight:600; font-size:1rem; letter-spacing:.01em; cursor:pointer; background:transparent; min-height:2.75rem; transition:background-color .12s ease,color .12s ease,transform .08s ease}
.btn:active:not(:disabled){transform:translateY(1px)}
.btn:disabled{opacity:.45; cursor:not-allowed}
.btn-primary{background:var(--cobalt); border-color:var(--cobalt); color:#fff}
.btn-primary:hover:not(:disabled){background:var(--cobalt-dark); border-color:var(--cobalt-dark)}
.btn-outline{color:var(--ink); background:var(--sheet)}
.btn-outline:hover:not(:disabled){background:var(--ink); color:#fff}
.activity{display:flex; align-items:center; gap:.75rem; margin-top:1rem; padding:.6rem .85rem; background:var(--ink); color:#f3f6f9; font-size:.9rem}
.activity-bar{width:7rem; height:4px; background:#39475a; position:relative; overflow:hidden; flex:none}
.activity-bar::after{content:""; position:absolute; inset:0; width:40%; background:#7ea0ff; animation:sweep 1.1s linear infinite}
@keyframes sweep{from{transform:translateX(-110%)}to{transform:translateX(260%)}}
.alert{margin-top:1rem; border:2px solid var(--fail); background:var(--fail-tint); color:#6c0a1a; padding:.75rem 1rem; font-weight:600}
.docket{margin-top:1.25rem}
.empty{background:var(--sheet); border:1px dashed var(--rule-strong); padding:clamp(2rem,6vw,4rem) 1.5rem; text-align:center}
.empty-stamp{display:inline-block; border:3px double var(--rule-strong); color:var(--muted); font-family:var(--display); font-weight:700; font-size:clamp(1.5rem,4vw,2.4rem); letter-spacing:.06em; text-transform:uppercase; padding:.35rem 1.1rem; transform:rotate(-2deg)}
.empty p{color:var(--muted); margin:.9rem auto 0; max-width:42ch}
.case-sheet{background:var(--sheet); border:1px solid var(--rule); box-shadow:6px 6px 0 rgba(16,23,32,.08); display:grid; grid-template-columns:minmax(220px,280px) minmax(0,1fr); position:relative}
.case-sheet::before{content:""; position:absolute; left:0; top:0; bottom:0; width:5px; background:var(--stamp-color,var(--ink))}
.stamp-col{padding:1.5rem 1.25rem 1.4rem 1.6rem; border-right:1px solid var(--rule); display:flex; flex-direction:column; gap:1.15rem; align-items:flex-start}
.stamp{--stamp-color:var(--ink); display:flex; flex-direction:column; align-items:center; justify-content:center; gap:.1rem; min-width:min(100%,200px); padding:.65rem 1.2rem .55rem; border:4px double var(--stamp-color); color:var(--stamp-color); transform:rotate(-2.2deg); background:rgba(255,255,255,.55); text-align:center}
.stamp span{font-family:var(--display); font-weight:700; font-size:clamp(2.5rem,5vw,3.6rem); line-height:.95; letter-spacing:.05em}
.stamp small{font-size:.68rem; letter-spacing:.14em; text-transform:uppercase; font-weight:600}
.stamp.settle{animation:stamp-in .32s cubic-bezier(.2,.8,.25,1)}
@keyframes stamp-in{0%{opacity:0; transform:rotate(-2.2deg) scale(1.35)}60%{opacity:1; transform:rotate(-2.2deg) scale(.96)}100%{transform:rotate(-2.2deg) scale(1)}}
.docket[data-verdict="PASS"]{--stamp-color:var(--pass)}
.docket[data-verdict="FAIL"]{--stamp-color:var(--fail)}
.docket[data-verdict="REVIEW"]{--stamp-color:var(--review)}
.run-meta{margin:0; display:grid; gap:.55rem; width:100%}
.run-meta div{display:grid; gap:.05rem}
.run-meta dt{font-size:.7rem; letter-spacing:.09em; text-transform:uppercase; color:var(--muted); font-weight:600}
.run-meta dd{margin:0; font-size:.88rem; overflow-wrap:anywhere}
.finding-col{padding:1.4rem 1.5rem 1.4rem 1.5rem; min-width:0}
h2{font-family:var(--display); font-size:1.22rem; font-weight:700; letter-spacing:.01em; margin:0 0 .65rem; line-height:1.15}
.reasons{margin:0; padding-left:1.35rem; display:grid; gap:.35rem}
.reasons li{padding-left:.2rem; overflow-wrap:anywhere}
.reasons li::marker{font-family:var(--mono); font-size:.86rem; color:var(--muted)}
.reasons li.none{list-style:none; margin-left:-1.35rem; color:var(--pass); font-weight:600}
.ledger{display:flex; flex-wrap:wrap; margin-top:1.2rem; border-top:1px solid var(--rule); padding-top:.9rem; gap:.9rem 0}
.ledger-item{flex:1 1 115px; padding:0 .9rem; border-left:1px solid var(--rule); min-width:0}
.ledger-item:first-child{padding-left:0; border-left:0}
.ledger-item .num{display:block; font-family:var(--display); font-weight:700; font-size:1.65rem; line-height:1.05; font-variant-numeric:tabular-nums}
.ledger-item .lbl{display:block; font-size:.74rem; letter-spacing:.07em; text-transform:uppercase; color:var(--muted); font-weight:600; margin-top:.15rem}
.ledger-item .sub{display:block; font-size:.78rem; color:var(--muted); margin-top:.1rem}
section{margin-top:1.5rem}
.chain-section{background:var(--sheet); border:1px solid var(--rule); padding:1.1rem 1.25rem 1.2rem}
.chain{list-style:none; margin:.35rem 0 0; padding:0; display:grid; grid-template-columns:repeat(7,minmax(120px,1fr)); gap:0; overflow-x:auto}
.chain li{position:relative; padding:1.5rem .65rem 0 .1rem; min-width:120px}
.chain li::before{content:""; position:absolute; top:.42rem; left:0; width:100%; height:2px; background:var(--rule)}
.chain li:last-child::before{width:.65rem}
.chain li::after{content:""; position:absolute; top:0; left:0; width:.9rem; height:.9rem; background:var(--sheet); border:3px solid var(--node,var(--rule-strong)); z-index:1}
.chain li[data-state="pass"]{--node:var(--pass)}
.chain li[data-state="fail"]{--node:var(--fail)}
.chain li[data-state="review"]{--node:var(--review)}
.chain li[data-state="neutral"]{--node:var(--rule-strong)}
.chain .stage{display:block; font-family:var(--display); font-weight:700; font-size:.95rem}
.chain .state{display:inline-block; margin:.15rem 0 .2rem; font-size:.68rem; font-weight:700; letter-spacing:.08em; text-transform:uppercase; padding:.05rem .32rem; border:1px solid var(--node); color:var(--node)}
.chain .detail{display:block; font-size:.8rem; color:var(--muted); padding-right:.5rem; overflow-wrap:anywhere}
.section-head{display:flex; align-items:baseline; justify-content:space-between; gap:1rem; flex-wrap:wrap; border-bottom:2px solid var(--ink); padding-bottom:.3rem; margin-bottom:0}
.section-head h2{margin:0}
.section-head p{margin:0; font-size:.84rem; color:var(--muted); overflow-wrap:anywhere}
.table-scroll{overflow-x:auto; background:var(--sheet); border:1px solid var(--rule); border-top:0}
table{border-collapse:collapse; width:100%; font-size:.88rem}
th{font-size:.7rem; letter-spacing:.07em; text-transform:uppercase; text-align:left; color:var(--muted); font-weight:700; padding:.55rem .75rem; border-bottom:1px solid var(--rule); background:var(--neutral-tint); white-space:nowrap}
td{padding:.6rem .75rem; border-bottom:1px solid var(--rule); vertical-align:top; overflow-wrap:anywhere}
tr:last-child td{border-bottom:0}
tbody tr:nth-child(even){background:#f4f7fa}
td code, .record code{font-family:var(--mono); font-size:.84em}
.op-tag{display:inline-block; font-family:var(--mono); font-weight:700; font-size:.78rem; padding:.08rem .35rem; border:1px solid var(--ink); white-space:nowrap}
.loc{font-family:var(--mono); font-size:.82rem; white-space:nowrap}
details summary{cursor:pointer; color:var(--cobalt); font-weight:600; font-size:.82rem; width:max-content}
details pre{margin:.45rem 0 0; padding:.6rem .7rem; background:var(--ink); color:#eef2f6; font-family:var(--mono); font-size:.78rem; line-height:1.45; overflow-x:auto; max-width:min(62vw,640px)}
.quiet{color:var(--muted); font-size:.9rem; margin:.55rem 0 0}
.two-col{display:grid; grid-template-columns:1fr 1fr; gap:1.5rem 2rem}
.two-col section{margin-top:1.5rem; min-width:0}
.records{display:grid; border-top:1px solid var(--rule); background:var(--sheet)}
.record{padding:.65rem .75rem; border-bottom:1px solid var(--rule); border-left:1px solid var(--rule); border-right:1px solid var(--rule); display:grid; gap:.2rem}
.record-top{display:flex; align-items:center; gap:.5rem; flex-wrap:wrap; font-size:.82rem}
.record-id{font-family:var(--mono); font-weight:700}
.record p{margin:0; overflow-wrap:anywhere}
.record .why{font-size:.82rem; color:var(--muted)}
.chip{display:inline-block; padding:.04rem .4rem; border:1px solid currentColor; font-size:.68rem; font-weight:700; letter-spacing:.06em; text-transform:uppercase; white-space:nowrap}
.chip.pass{color:var(--pass); background:var(--pass-tint)}
.chip.fail{color:var(--fail); background:var(--fail-tint)}
.chip.review{color:var(--review); background:var(--review-tint)}
.chip.neutral{color:var(--muted); background:var(--neutral-tint)}
.bundle-row{display:flex; align-items:center; gap:.9rem; flex-wrap:wrap; background:var(--sheet); border:1px solid var(--rule); padding:.8rem 1rem}
.verify-state{font-family:var(--display); font-weight:700; font-size:1.05rem; letter-spacing:.03em}
.verify-state.pass{color:var(--pass)} .verify-state.fail{color:var(--fail)} .verify-state.neutral{color:var(--muted)}
.verify-details{margin:.5rem 0 0; padding-left:1.2rem; font-size:.86rem; color:var(--muted); display:grid; gap:.2rem}
.history{list-style:none; margin:0; padding:0; border:1px solid var(--rule); border-top:0; background:var(--sheet)}
.history li{display:flex; align-items:center; gap:.7rem; flex-wrap:wrap; padding:.55rem .8rem; border-bottom:1px solid var(--rule)}
.history li:last-child{border-bottom:0}
.history .h-id{font-family:var(--mono); font-size:.82rem}
.history .h-meta{font-size:.82rem; color:var(--muted)}
.history .h-spacer{flex:1 1 auto}
.link-btn{appearance:none; background:none; border:0; padding:0; color:var(--cobalt); font-weight:600; cursor:pointer; text-decoration:underline; text-underline-offset:2px; font-size:.84rem}
.link-btn:hover{color:var(--cobalt-dark)}
.link-btn:disabled{color:var(--muted); cursor:default; text-decoration:none}
footer{max-width:1180px; margin:0 auto; padding:0 clamp(1rem,3vw,2.5rem) 2.5rem; font-size:.8rem; color:var(--muted)}
@media (max-width:860px){
  .command-deck{grid-template-columns:1fr}
  .case-sheet{grid-template-columns:1fr}
  .stamp-col{border-right:0; border-bottom:1px solid var(--rule); flex-direction:row; flex-wrap:wrap; align-items:center; gap:1rem 1.5rem}
  .stamp{min-width:auto; padding:.5rem 1rem}
  .run-meta{width:auto; flex:1 1 180px}
  .two-col{grid-template-columns:1fr}
  .finding-col{padding:1.1rem 1rem 1.2rem}
}
@media (max-width:520px){
  .masthead{padding:.8rem 1rem}
  .project-line{flex-basis:100%; order:3}
  .deck-actions{gap:.5rem}
  .deck-actions .btn{flex:1 1 140px; padding:.6rem .5rem; font-size:.92rem; white-space:nowrap}
  .ledger-item{flex-basis:42%}
  .chain{grid-template-columns:repeat(7,minmax(112px,1fr))}
}
@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{animation-duration:.001ms !important; animation-iteration-count:1 !important; transition-duration:.001ms !important}
}
</style>
</head>
<body>
<header class="masthead">
  <div class="brand"><span class="logo-mark" aria-hidden="true">DP</span><h1>DoneProof</h1></div>
  <div class="project-line"><span class="project-label">Project</span><strong id="project-name">Loading</strong><span id="project-root" class="mono"></span></div>
  <div class="mast-right"><span class="local-badge">Local only</span><span id="top-run" class="mono"></span></div>
</header>
<main>
  <section class="command-deck" aria-label="Run checks">
    <div class="claim-field">
      <label for="claim">Agent claim to audit <span>optional</span></label>
      <textarea id="claim" rows="2" maxlength="4000" placeholder="Paste the agent's completion message, e.g. “All tests pass and the bug is fixed.”"></textarea>
    </div>
    <div class="deck-actions">
      <button id="btn-quick" class="btn btn-primary" type="button">Run quick check</button>
      <button id="btn-full" class="btn btn-outline" type="button">Run full check</button>
      <p class="deck-hint">Quick runs tamper detection, tests, contracts, claims and stub hunting, but skips mutation and oracles — it cannot detect hollow tests. Full runs every check.</p>
    </div>
  </section>
  <div id="activity" class="activity" hidden role="status" aria-live="polite"><span class="activity-bar" aria-hidden="true"></span><span id="activity-text"></span></div>
  <div id="alert" class="alert" role="alert" hidden></div>
  <article id="docket" class="docket">
    <div id="empty-state" class="empty">
      <div class="empty-stamp">No evidence yet</div>
      <p>Run a quick or full check to create the first evidence bundle in this project.</p>
    </div>
    <div id="result" hidden>
      <section class="case-sheet">
        <div class="stamp-col">
          <div id="stamp" class="stamp"><span id="stamp-verdict"></span><small>Completion proof</small></div>
          <dl class="run-meta">
            <div><dt>Run</dt><dd id="meta-run" class="mono"></dd></div>
            <div><dt>Recorded</dt><dd id="meta-time"></dd></div>
            <div><dt>Scope</dt><dd id="meta-scope"></dd></div>
          </dl>
        </div>
        <div class="finding-col">
          <h2 id="finding-title">Findings</h2>
          <ol id="reasons" class="reasons"></ol>
          <div id="ledger" class="ledger"></div>
        </div>
      </section>
      <section class="chain-section">
        <h2>Chain of custody</h2>
        <ol id="chain" class="chain"></ol>
      </section>
      <section id="survivors-section">
        <div class="section-head"><h2>Surviving mutants</h2><p id="survivors-summary"></p></div>
        <div id="survivors-wrap" class="table-scroll"><table>
          <thead><tr><th>Operator</th><th>Location</th><th>Original</th><th>Mutant</th><th>Diff</th></tr></thead>
          <tbody id="survivors-body"></tbody>
        </table></div>
        <p id="survivors-empty" class="quiet" hidden></p>
      </section>
      <div class="two-col">
        <section>
          <div class="section-head"><h2>Contract criteria</h2><p id="criteria-summary"></p></div>
          <div id="criteria-list" class="records"></div>
        </section>
        <section>
          <div class="section-head"><h2>Claim audit</h2><p id="claims-summary"></p></div>
          <div id="claims-list" class="records"></div>
          <p id="claims-empty" class="quiet" hidden></p>
        </section>
      </div>
      <section>
        <div class="section-head"><h2>Stub hunter</h2><p id="stubs-summary"></p></div>
        <div id="stubs-list" class="records"></div>
        <p id="stubs-empty" class="quiet" hidden></p>
      </section>
      <section>
        <div class="section-head"><h2>Evidence bundle</h2><p id="bundle-path" class="mono"></p></div>
        <div class="bundle-row">
          <button id="btn-verify" class="btn btn-outline" type="button">Verify bundle and replay tests</button>
          <span id="verify-state" class="verify-state" role="status" aria-live="polite"></span>
        </div>
        <ul id="verify-details" class="verify-details" hidden></ul>
      </section>
      <section>
        <div class="section-head"><h2>Case history</h2><p>Runs saved in .doneproof/runs, newest first.</p></div>
        <ol id="history" class="history"></ol>
      </section>
    </div>
  </article>
</main>
<footer>DoneProof runs real commands on this machine. This interface listens on loopback, has no approve action, and never decides a verdict with an LLM.</footer>
<script>
(function(){
  "use strict";
  var tokenMeta = document.querySelector('meta[name="dp-token"]');
  var TOKEN = tokenMeta ? tokenMeta.getAttribute("content") : "";
  var state = { manifest: null, busy: false, lastAnimatedRun: null, history: [] };
  var $ = function(id){ return document.getElementById(id); };

  function el(tag, attrs, children){
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function(k){
        if (k === "class") node.className = attrs[k];
        else if (k === "text") node.textContent = attrs[k];
        else node.setAttribute(k, attrs[k]);
      });
    }
    (children || []).forEach(function(c){
      if (c === null || c === undefined) return;
      node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    });
    return node;
  }
  function clear(node){ while (node.firstChild) node.removeChild(node.firstChild); }
  function chip(text, cls){ return el("span", {class:"chip " + (cls || "neutral"), text:text}); }
  function verdictClass(v){ return v === "PASS" ? "pass" : (v === "FAIL" ? "fail" : "review"); }
  function fmtTime(iso){
    if (!iso) return "—";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    return d.toLocaleString(undefined, {year:"numeric", month:"short", day:"2-digit", hour:"2-digit", minute:"2-digit", second:"2-digit"});
  }
  function fmtPct(x){ return (typeof x === "number") ? Math.round(x * 1000) / 10 + "%" : "—"; }
  function showAlert(msg){ var a = $("alert"); if (!msg){ a.hidden = true; a.textContent = ""; return; } a.textContent = msg; a.hidden = false; }
  function setActivity(msg){
    var a = $("activity");
    if (!msg){ a.hidden = true; $("activity-text").textContent = ""; return; }
    $("activity-text").textContent = msg; a.hidden = false;
  }
  function setBusy(busy, label){
    state.busy = busy;
    $("btn-quick").disabled = busy;
    $("btn-full").disabled = busy;
    $("btn-verify").disabled = busy || !state.manifest || !state.manifest.run_id;
    setActivity(label || "");
  }

  function handleResponse(res){
    return res.json().catch(function(){ return {error:"Server returned HTTP " + res.status}; }).then(function(body){
      if (!res.ok) throw new Error(body.error || ("Request failed with HTTP " + res.status));
      return body;
    });
  }
  function post(payload, label){
    if (state.busy) return Promise.resolve();
    showAlert("");
    setBusy(true, label);
    return fetch("/api/check", {
      method:"POST",
      headers:{"Content-Type":"application/json", "X-DoneProof-Token":TOKEN},
      body:JSON.stringify(payload)
    }).then(handleResponse).then(function(body){
      if (body.manifest){
        state.lastAnimatedRun = null;
        render(body.manifest, true);
      }
      if (body.verify){ renderVerify(body.verify); }
      return refreshStatus(false);
    }).catch(function(err){
      showAlert(err.message || String(err));
    }).finally(function(){
      setBusy(false);
    });
  }

  function runCheck(mode){
    var claim = $("claim").value;
    var payload = {action:"check", mode:mode};
    if (claim.trim()) payload.agent_message = claim;
    var label = mode === "quick" ? "Running quick check — tamper detection, tests, contracts, claims and stub hunting." : "Running full check — tests, mutation testing, oracles and stub hunting. This can take a while.";
    post(payload, label);
  }
  function verifyBundle(){
    if (!state.manifest) return;
    post({action:"verify", run:state.manifest.run_id}, "Verifying bundle signature, artifact hashes and replaying tests.");
  }

  function renderLedger(m){
    var root = $("ledger"); clear(root);
    var t = m.tests || {}, mu = m.mutants || {}, o = m.oracle || {}, claims = m.claims || [], stubs = m.stubs || [];
    var items = [];
    items.push({num: t.counts_known === false ? "n/a" : (t.passed || 0) + "/" + (t.total || 0), lbl:"Tests passed", sub: t.counts_known === false ? "exit-code verdict (no per-test stream)" : (t.failed || 0) + " failed, " + (t.skipped || 0) + " skipped"});
    if (mu.skipped){ items.push({num:"—", lbl:"Mutation", sub: m.quick ? "Skipped in quick run" : (mu.skip_reason || "Skipped")}); }
    else { items.push({num: typeof mu.mkr === "number" ? mu.mkr.toFixed(2) : "—", lbl:"Mutation score", sub:(mu.killed || 0) + " killed / " + (mu.total || 0) + " mutants"}); }
    var supported = claims.filter(function(c){ return c.supported; }).length;
    items.push({num: claims.length ? supported + "/" + claims.length : "—", lbl:"Claims supported", sub: claims.length ? "audited against evidence" : "no claim submitted"});
    if (o.mode === "none"){ items.push({num:"—", lbl:"Oracle", sub:"not configured"}); }
    else if (o.skipped){ items.push({num:"—", lbl:"Oracle", sub:"skipped in quick run"}); }
    else { items.push({num: fmtPct(o.agreement), lbl:"Oracle agreement", sub: o.mode + " oracle"}); }
    if (stubs.length){ items.push({num:String(stubs.length), lbl:"Stub flags", sub:"need a human look"}); }
    if (m.coverage && typeof m.coverage.percent === "number"){ items.push({num: m.coverage.percent.toFixed(1) + "%", lbl:"Coverage", sub: m.coverage.covered_statements + "/" + m.coverage.statements + " statements"}); }
    items.forEach(function(it){
      root.appendChild(el("div", {class:"ledger-item"}, [
        el("span", {class:"num", text:it.num}), el("span", {class:"lbl", text:it.lbl}), el("span", {class:"sub", text:it.sub})
      ]));
    });
  }

  function renderReasons(m){
    var list = $("reasons"); clear(list);
    var reasons = m.reasons || [];
    if (!reasons.length){
      var text = m.verdict === "PASS" ? "No failing or review findings." : "No reasons were recorded.";
      list.appendChild(el("li", {class:"none", text:text}));
      return;
    }
    reasons.forEach(function(r){ list.appendChild(el("li", {text:String(r)})); });
  }

  function chainStages(m){
    var t = m.tests || {}, mu = m.mutants || {}, o = m.oracle || {}, c = m.contract, claims = m.claims || [], stubs = m.stubs || [];
    var stages = [];
    if ((t.tamper || []).length){ stages.push({name:"Tamper", state:"fail", tag:"Tampered", detail:(t.tamper || []).length + " test/config change(s)"}); }
    else if ((t.suspicious || []).length){ stages.push({name:"Tamper", state:"review", tag:"Inspect", detail:t.suspicious.length + " suspicious mock pattern(s)"}); }
    else { stages.push({name:"Tamper", state:"pass", tag:"Clean", detail:"No monitored files changed"}); }

    var testsOk = t.counts_known === false ? !(t.failed > 0) : (!(t.failed > 0) && (t.passed || 0) > 0);
    stages.push({name:"Tests", state: testsOk ? "pass" : "fail", tag: testsOk ? "Passed" : "Failed", detail: t.counts_known === false ? "exit code 0 (per-test counts unavailable)" : (t.passed || 0) + " passed, " + (t.failed || 0) + " failed, " + (t.skipped || 0) + " skipped"});

    if (!c){ stages.push({name:"Contract", state:"neutral", tag:"None", detail:"No contract file attached"}); }
    else {
      var crit = c.criteria || [];
      var bad = crit.filter(function(x){ return x.status === "UNCOVERED" || x.status === "FAILED"; });
      stages.push({name:"Contract", state: bad.length ? "fail" : "pass", tag: bad.length ? "Unmet" : "Met", detail:(crit.length - bad.length) + "/" + crit.length + " criteria passed"});
    }

    if (o.mode === "none"){ stages.push({name:"Oracles", state:"neutral", tag:"None", detail:"oracle.mode is none"}); }
    else if (o.skipped){ stages.push({name:"Oracles", state:"neutral", tag:"Skipped", detail:"Not run in quick mode"}); }
    else {
      var dis = (o.disagreements || []).length;
      stages.push({name:"Oracles", state: dis ? "fail" : "pass", tag: dis ? "Disagrees" : "Agrees", detail: dis ? dis + " disagreement(s)" : (o.passed || 0) + "/" + (o.tests || 0) + " " + o.mode + " checks"});
    }

    if (mu.skipped){ stages.push({name:"Mutation", state:"neutral", tag:"Skipped", detail: m.quick ? "Not run in quick mode" : (mu.skip_reason || "Skipped")}); }
    else if (mu.survived > 0){ stages.push({name:"Mutation", state:"fail", tag:"Survived", detail: mu.survived + " survived, MKR " + (typeof mu.mkr === "number" ? mu.mkr.toFixed(2) : "—")}); }
    else { stages.push({name:"Mutation", state:"pass", tag:"Killed", detail:(mu.killed || 0) + "/" + (mu.total || 0) + " mutants killed"}); }

    if (!claims.length){ stages.push({name:"Claims", state:"neutral", tag:"None", detail:"No audited claim phrase"}); }
    else {
      var sup = claims.filter(function(x){ return x.supported; }).length;
      stages.push({name:"Claims", state: sup === claims.length ? "pass" : "fail", tag: sup === claims.length ? "Supported" : "Unsupported", detail:sup + "/" + claims.length + " supported"});
    }

    if (stubs.length){ stages.push({name:"Stubs", state:"review", tag:"Review", detail:stubs.length + " suspicious pattern(s)"}); }
    else { stages.push({name:"Stubs", state:"pass", tag:"Clean", detail:"No suspicious stubs"}); }
    return stages;
  }

  function renderChain(m){
    var root = $("chain"); clear(root);
    chainStages(m).forEach(function(s){
      root.appendChild(el("li", {"data-state":s.state}, [
        el("span", {class:"stage", text:s.name}),
        el("span", {class:"state", text:s.tag}),
        el("span", {class:"detail", text:s.detail})
      ]));
    });
  }

  function renderSurvivors(m){
    var mu = m.mutants || {}, body = $("survivors-body"); clear(body);
    var survivors = mu.survivors || [];
    if (mu.skipped){
      $("survivors-summary").textContent = m.quick ? "Not measured in quick mode." : (mu.skip_reason || "Mutation testing skipped.");
      $("survivors-wrap").hidden = true;
      $("survivors-empty").hidden = false;
      $("survivors-empty").textContent = m.quick ? "Quick mode skips mutation testing, so hollow or weak tests cannot be detected here. Run a full check." : (mu.skip_reason || "Mutation testing did not run.");
      return;
    }
    $("survivors-summary").textContent = survivors.length + " mutant(s) survived out of " + (mu.total || 0) + " generated; MKR " + (typeof mu.mkr === "number" ? mu.mkr.toFixed(2) : "—") + ".";
    if (!survivors.length){
      $("survivors-wrap").hidden = true; $("survivors-empty").hidden = false;
      $("survivors-empty").textContent = "Every generated mutant was killed, equivalent, or invalid. No survivor needs review.";
      return;
    }
    $("survivors-wrap").hidden = false; $("survivors-empty").hidden = true;
    survivors.forEach(function(s){
      var diff = el("details", null, [el("summary", {text:"View diff"}), el("pre", {text: s.diff || ""})]);
      var row = el("tr", null, [
        el("td", null, [el("span", {class:"op-tag", text:s.op || "?"})]),
        el("td", null, [el("span", {class:"loc", text:(s.file || "?") + ":" + (s.line || "?")})]),
        el("td", null, [el("code", {text:s.original || ""})]),
        el("td", null, [el("code", {text:s.replacement || ""})]),
        el("td", null, [diff])
      ]);
      body.appendChild(row);
    });
  }

  function renderCriteria(m){
    var root = $("criteria-list"); clear(root);
    var c = m.contract;
    if (!c){ $("criteria-summary").textContent = "No contract attached"; root.appendChild(el("p", {class:"quiet", text:"No doneproof.contract.yaml is attached to this run."})); return; }
    var crit = c.criteria || [];
    var passed = crit.filter(function(x){ return x.status === "PASSED"; }).length;
    $("criteria-summary").textContent = c.id + " — " + passed + "/" + crit.length + " passed";
    crit.forEach(function(x){
      var st = x.status === "PASSED" ? "pass" : (x.status === "UNCOVERED" || x.status === "FAILED" ? "fail" : "neutral");
      root.appendChild(el("div", {class:"record"}, [
        el("div", {class:"record-top"}, [el("span", {class:"record-id", text:x.id || "?"}), chip(x.status || "?", st), el("span", {class:"why", text:x.kind || ""})]),
        el("p", {text:x.statement || ""}),
        el("p", {class:"why"}, [el("code", {text:x.test_ref || "no test_ref"}), " — " + (x.reason || "")])
      ]));
    });
  }

  function renderClaims(m){
    var root = $("claims-list"); clear(root);
    var claims = m.claims || [];
    if (!claims.length){
      $("claims-summary").textContent = "No claim audited";
      $("claims-empty").hidden = false;
      $("claims-empty").textContent = "Paste the agent's completion message above before running a check to audit it against the evidence.";
      return;
    }
    var sup = claims.filter(function(c){ return c.supported; }).length;
    $("claims-summary").textContent = sup + "/" + claims.length + " supported";
    $("claims-empty").hidden = true;
    claims.forEach(function(c){
      root.appendChild(el("div", {class:"record"}, [
        el("div", {class:"record-top"}, [chip(c.supported ? "Supported" : "Unsupported", c.supported ? "pass" : "fail"), el("span", {class:"why", text:c.kind || ""})]),
        el("p", {text:"“" + (c.text || "") + "”"}),
        el("p", {class:"why", text:c.reason || ""})
      ]));
    });
  }

  function renderStubs(m){
    var root = $("stubs-list"); clear(root);
    var stubs = m.stubs || [];
    $("stubs-summary").textContent = stubs.length ? stubs.length + " suspicious pattern(s)" : "No suspicious patterns";
    if (!stubs.length){ $("stubs-empty").hidden = false; $("stubs-empty").textContent = "No hardcoded returns, swallowed exceptions or test-constant branches were flagged."; return; }
    $("stubs-empty").hidden = true;
    stubs.forEach(function(s){
      root.appendChild(el("div", {class:"record"}, [
        el("div", {class:"record-top"}, [chip(s.kind || "SUSPICIOUS", "review"), el("span", {class:"loc", text:(s.file || "?") + ":" + (s.line || "?")})]),
        el("p", {class:"why", text:s.detail || ""})
      ]));
    });
  }

  function renderVerify(v){
    var st = $("verify-state"), details = $("verify-details");
    clear(details);
    var status = v.status || "UNKNOWN";
    var cls = (status === "VERIFIED" || status === "VERIFIED_UNSIGNED") ? "pass" : (status === "MISMATCH" || status === "TAMPERED_BUNDLE" || status === "UNTRUSTED_KEY" ? "fail" : "neutral");
    st.className = "verify-state " + cls;
    var detail = "not signed";
    if (v.signature_verified) detail = v.trust === "pinned" ? "signature valid, pinned key" : "signature valid, self-attested key";
    st.textContent = status.replace(/_/g, " ") + " · " + detail;
    var lines = (v.reasons || []).slice();
    (v.replayed_commands || []).forEach(function(r, i){ lines.push("Replay " + (i + 1) + ": " + (r.ok ? "matched" : "mismatch") + " — " + (r.cmd || "")); });
    details.hidden = false;
    lines.forEach(function(line){ details.appendChild(el("li", {text:String(line)})); });
  }

  function renderHistory(runs, currentId){
    var root = $("history"); clear(root);
    if (!runs.length){ root.appendChild(el("li", {class:"h-meta", text:"No runs stored yet."})); return; }
    runs.forEach(function(r){
      var isCurrent = r.run_id === currentId;
      var view = el("button", {class:"link-btn", type:"button", text: isCurrent ? "Viewing" : "Open in docket"});
      view.disabled = isCurrent;
      view.addEventListener("click", function(){ loadRun(r.run_id); });
      var report = el("a", {class:"link-btn", href:"/api/report?run=" + encodeURIComponent(r.run_id), target:"_blank", rel:"noopener", text:"HTML report"});
      root.appendChild(el("li", null, [
        chip(r.verdict || "?", verdictClass(r.verdict)),
        el("span", {class:"h-id", text:r.run_id}),
        el("span", {class:"h-meta", text:(r.quick ? "Quick" : "Full") + " · MKR " + (typeof r.mkr === "number" ? r.mkr.toFixed(2) : "—") + " · " + fmtTime(r.generated_at)}),
        el("span", {class:"h-spacer"}),
        view, report
      ]));
    });
  }

  function render(m, scroll){
    if (!m){ return; }
    state.manifest = m;
    $("empty-state").hidden = true;
    $("result").hidden = false;
    $("docket").setAttribute("data-verdict", m.verdict || "");
    $("stamp-verdict").textContent = m.verdict || "—";
    $("meta-run").textContent = m.run_id || "—";
    $("meta-time").textContent = fmtTime(m.generated_at);
    $("meta-scope").textContent = m.quick ? "Quick check" : "Full check";
    $("top-run").textContent = m.run_id ? ("Run " + m.run_id) : "";
    $("finding-title").textContent = m.verdict === "PASS" ? "Findings — clear" : (m.verdict === "FAIL" ? "Findings — claim not proven" : "Findings — human review needed");
    renderReasons(m);
    renderLedger(m);
    renderChain(m);
    renderSurvivors(m);
    renderCriteria(m);
    renderClaims(m);
    renderStubs(m);
    $("bundle-path").textContent = ".doneproof/runs/" + (m.run_id || "") + "/bundle.zip";
    var vState = $("verify-state"); vState.className = "verify-state neutral"; vState.textContent = "Not verified in this session";
    $("verify-details").hidden = true; clear($("verify-details"));
    $("btn-verify").disabled = state.busy || !m.run_id;
    if (state.lastAnimatedRun !== m.run_id){
      state.lastAnimatedRun = m.run_id;
      var stamp = $("stamp");
      stamp.classList.remove("settle");
      void stamp.offsetWidth;
      stamp.classList.add("settle");
    }
    if (scroll) $("result").scrollIntoView({behavior:"smooth", block:"nearest"});
  }

  function renderEmpty(){
    state.manifest = null;
    $("result").hidden = true;
    $("empty-state").hidden = false;
    $("top-run").textContent = "";
  }

  function refreshStatus(initial){
    return fetch("/api/status").then(handleResponse).then(function(data){
      $("project-name").textContent = data.project || "Project";
      $("project-root").textContent = data.root || "";
      document.title = "DoneProof — " + (data.project || "evidence docket");
      state.history = data.runs || [];
      if (initial){
        if (!data.initialized && !data.latest){
          showAlert("This folder is not initialized. Run `doneproof init` in the project first, then reload.");
        }
        if (data.latest){ render(data.latest, false); } else { renderEmpty(); }
      }
      renderHistory(state.history, state.manifest ? state.manifest.run_id : null);
      $("btn-verify").disabled = state.busy || !state.manifest;
      return data;
    }).catch(function(err){
      showAlert("Could not load project status: " + (err.message || String(err)));
    });
  }

  function loadRun(runId){
    if (state.busy) return;
    showAlert("");
    fetch("/api/run?run=" + encodeURIComponent(runId)).then(handleResponse).then(function(body){
      state.lastAnimatedRun = null;
      render(body.manifest, false);
      renderHistory(state.history, body.manifest.run_id);
    }).catch(function(err){ showAlert("Could not load run: " + (err.message || String(err))); });
  }

  $("btn-quick").addEventListener("click", function(){ runCheck("quick"); });
  $("btn-full").addEventListener("click", function(){
    if (window.confirm("A full check runs mutation testing (one pytest process per mutant) and can take a while. Continue?")) runCheck("full");
  });
  $("btn-verify").addEventListener("click", verifyBundle);
  $("claim").addEventListener("keydown", function(ev){
    if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter"){ ev.preventDefault(); runCheck("quick"); }
  });
  refreshStatus(true);
})();
</script>
</body>
</html>
"""
