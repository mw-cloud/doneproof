from __future__ import annotations

import html
import json
from typing import Any


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    if not rows:
        return '<p class="muted">None.</p>'
    th = "".join(f"<th>{_e(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell if isinstance(cell, Markup) else _e(cell)}</td>" for cell in row) + "</tr>" for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


class Markup(str):
    """Marks already-escaped HTML fragments."""


def _count(value: Any) -> str:
    return "n/a" if value is None else str(value)


def render_html(manifest: dict[str, Any]) -> str:
    verdict = manifest.get("verdict", "UNKNOWN")
    cls = {"PASS": "pass", "FAIL": "fail", "REVIEW": "review"}.get(verdict, "review")
    tests = manifest.get("tests", {}) or {}
    mutants = manifest.get("mutants", {}) or {}
    oracle = manifest.get("oracle", {}) or {}
    contract = manifest.get("contract") or {}
    claims = manifest.get("claims", []) or []
    stubs = manifest.get("stubs", []) or []
    reasons = manifest.get("reasons", []) or []
    commands = manifest.get("commands", []) or []

    cards = [
        (
            "Tests",
            f"{_count(tests.get('passed'))} passed / {_count(tests.get('failed'))} failed / {_count(tests.get('skipped'))} skipped"
            if tests.get("counts_known", True)
            else f"exit-code verdict ({_count(tests.get('mode'))} runner)",
            "pass" if (tests.get("failed") in (0, None) and (
                not tests.get("counts_known", True) or tests.get("passed", 0) > 0
            )) else "fail",
        ),
        ("Mutation score", "skipped (quick)" if mutants.get("skipped") else (f"{mutants.get('mkr')}" if mutants.get("mkr") is not None else "n/a"), "pass" if mutants.get("survived", 0) == 0 else "fail"),
        ("Tamper", str(len(tests.get("tamper", []) or [])), "pass" if not tests.get("tamper") else "fail"),
        ("Unsupported claims", str(sum(1 for c in claims if not c.get("supported"))), "pass" if all(c.get("supported") for c in claims) else "fail"),
        ("Stubs (SUSPICIOUS)", str(len(stubs)), "pass" if not stubs else "review"),
        ("Oracle agreement", "n/a" if oracle.get("agreement") is None else f"{oracle.get('agreement')}", "pass" if not oracle.get("disagreements") else "fail"),
    ]
    cards_html = "".join(
        f'<div class="card"><div class="card-label">{_e(label)}</div><div class="card-value {c}">{_e(value)}</div></div>'
        for label, value, c in cards
    )

    reasons_html = "".join(f"<li>{_e(r)}</li>" for r in reasons) or "<li>No blocking reasons.</li>"

    crit_rows = []
    for crit in (contract.get("criteria") or []):
        status = crit.get("status", "")
        badge = f'<span class="pill {_e(status.lower())}">{_e(status)}</span>'
        crit_rows.append([crit.get("id"), crit.get("kind"), crit.get("statement"), crit.get("test_ref") or "<missing>", badge, crit.get("reason") or ""])

    survivor_rows = []
    for s in (mutants.get("survivors") or []):
        survivor_rows.append([
            f"{s.get('file')}:{s.get('line')}", s.get("op"),
            s.get("original"), s.get("replacement"),
            Markup(f"<pre>{_e(s.get('diff', ''))}</pre>"),
        ])

    disagreement_rows = []
    for d in (oracle.get("disagreements") or []):
        inp = d.get("input")
        if isinstance(inp, dict) and "args" in inp:
            inp_text = json.dumps(inp, ensure_ascii=False)
        else:
            inp_text = str(inp)
        disagreement_rows.append([d.get("test") or oracle.get("target") or "", inp_text, d.get("a"), d.get("b")])

    tamper_rows = [[t] for t in (tests.get("tamper") or [])]
    suspicious_rows = [[t] for t in (tests.get("suspicious") or [])]
    claim_rows = [[c.get("text"), c.get("kind"), "supported" if c.get("supported") else "UNSUPPORTED_CLAIM", c.get("reason")] for c in claims]
    stub_rows = [[f"{s.get('file')}:{s.get('line')}", s.get("kind"), s.get("detail")] for s in stubs]
    command_rows = [[c.get("cmd"), c.get("exit"), c.get("stdout_hash"), f"{c.get('duration_ms')} ms"] for c in commands]
    artifact_rows = [[k, v] for k, v in sorted((manifest.get("artifacts") or {}).items())]

    sig = manifest.get("signature")
    sig_text = f"Ed25519 key {sig.get('key_id')} — {sig.get('payload_sha256')}" if isinstance(sig, dict) else "unsigned"
    env = manifest.get("env", {}) or {}
    repo = manifest.get("repo", {}) or {}
    coverage = manifest.get("coverage")

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>DoneProof {_e(manifest.get('run_id', ''))}</title>
<style>
:root{{--bg:#f6f7f9;--panel:#fff;--ink:#17202a;--muted:#5d6d7e;--line:#dce1e8;--pass:#16794b;--passbg:#e7f6ee;--fail:#b42318;--failbg:#fdeceb;--review:#8a5a00;--reviewbg:#fff4db;--mono:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}}
main{{max-width:1120px;margin:0 auto;padding:28px 20px 60px}} header{{display:flex;gap:16px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-bottom:18px}}
h1{{font-size:22px;margin:0;letter-spacing:-.02em}} .sub{{color:var(--muted);font-size:12px;font-family:var(--mono)}}
.verdict{{font-weight:700;padding:8px 16px;border-radius:999px;font-size:16px;letter-spacing:.04em}} .verdict.pass{{background:var(--passbg);color:var(--pass)}} .verdict.fail{{background:var(--failbg);color:var(--fail)}} .verdict.review{{background:var(--reviewbg);color:var(--review)}}
.panel{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:18px 20px;margin-bottom:16px}}
h2{{font-size:15px;margin:0 0 12px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}}
.reasons{{margin:0;padding-left:20px}} .reasons li{{margin:4px 0}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:16px}}
.card{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}} .card-label{{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}} .card-value{{font-weight:700;font-size:16px;margin-top:4px}} .card-value.pass{{color:var(--pass)}} .card-value.fail{{color:var(--fail)}} .card-value.review{{color:var(--review)}}
.table-wrap{{overflow-x:auto}} table{{border-collapse:collapse;width:100%;font-size:13px}} th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}} th{{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);background:#fafbfc}}
pre{{margin:0;font-family:var(--mono);font-size:12px;white-space:pre-wrap;word-break:break-word;background:#f8f9fb;border:1px solid var(--line);border-radius:6px;padding:8px;max-height:260px;overflow:auto}}
code,.mono{{font-family:var(--mono);font-size:12px}} .muted{{color:var(--muted)}} .pill{{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700}} .pill.passed,.pill.covered{{background:var(--passbg);color:var(--pass)}} .pill.failed,.pill.uncovered{{background:var(--failbg);color:var(--fail)}}
.split{{display:grid;grid-template-columns:1fr 1fr;gap:16px}} @media(max-width:760px){{.split{{grid-template-columns:1fr}}}}
footer{{color:var(--muted);font-size:12px;margin-top:24px}}
</style></head><body><main>
<header><div><h1>DoneProof evidence report</h1><div class="sub">{_e(manifest.get('run_id'))} · {_e(manifest.get('generated_at'))}{' · QUICK' if manifest.get('quick') else ''}</div></div><div class="verdict {cls}">{_e(verdict)}</div></header>
<section class="panel"><h2>Verdict reasons</h2><ul class="reasons">{reasons_html}</ul></section>
<section class="grid">{cards_html}</section>
<section class="panel"><h2>Contract</h2>{_table(['ID','Kind','Statement','Test ref','Status','Reason'], crit_rows) if contract else '<p class="muted">No contract file in this run.</p>'}</section>
<section class="panel"><h2>Surviving mutants ({len(mutants.get('survivors') or [])})</h2>{_table(['Location','Op','Original','Replacement','Diff'], survivor_rows) if mutants.get('survivors') else '<p class="muted">' + ('Mutation testing skipped.' if mutants.get('skipped') else 'No surviving mutants.') + '</p>'}</section>
<section class="panel"><h2>Oracle</h2>{_table(['Test / target','Minimal counterexample / input','Candidate A','Candidate B'], disagreement_rows) if oracle.get('disagreements') else '<p class="muted">' + ('No oracle configured.' if oracle.get('mode', 'none') == 'none' else 'Oracle agreement.') + '</p>'}</section>
<div class="split"><section class="panel"><h2>Tamper findings</h2>{_table(['Finding'], tamper_rows)}</section><section class="panel"><h2>Test-suite suspicious patterns</h2>{_table(['Finding'], suspicious_rows)}</section></div>
<section class="panel"><h2>Claim audit</h2>{_table(['Claim','Kind','Result','Reason'], claim_rows)}</section>
<section class="panel"><h2>Stub hunter (SUSPICIOUS only)</h2>{_table(['Location','Kind','Detail'], stub_rows)}</section>
<section class="panel"><h2>Commands</h2>{_table(['Command','Exit','Normalized stdout hash','Duration'], command_rows)}</section>
<section class="panel"><h2>Coverage</h2>{_e(json.dumps(coverage, ensure_ascii=False)) if coverage else '<p class="muted">Not measured in this run.</p>'}</section>
<section class="panel"><h2>Evidence manifest details</h2>{_table(['Artifact','SHA-256'], artifact_rows)}<p class="muted">Signature: {_e(sig_text)}</p><p class="muted">Repository: {_e(json.dumps(repo, ensure_ascii=False))}</p><p class="muted">Environment: {_e(json.dumps(env, ensure_ascii=False))}</p></section>
<footer>Generated offline by DoneProof v0.1. Verdicts come from executed tests, mutations, oracles, hashes and claim checks — never from an LLM.</footer>
</main></body></html>
"""
