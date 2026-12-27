#!/usr/bin/env python3
"""Render docs/demo.gif from real DoneProof CLI runs on the three examples.

Every line shown in the GIF is derived from an actual `doneproof check` or
`doneproof verify` execution; nothing is hand-written demo output.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "demo.gif"
W, H = 1120, 660
BG = (13, 17, 23)
BG2 = (22, 27, 34)
FG = (230, 237, 243)
MUTED = (139, 148, 158)
GREEN = (63, 185, 80)
RED = (248, 81, 73)
YELLOW = (210, 153, 34)
CYAN = (86, 182, 194)


def _font(size: int):
    for name in ("consola.ttf", "cour.ttf", "DejaVuSansMono.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


FONT = _font(19)
FONT_B = _font(21)
FONT_SMALL = _font(15)


def run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "doneproof", *args], cwd=str(root), env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )


def collect_stages() -> list[tuple[str, list[str]]]:
    stages: list[tuple[str, list[str]]] = []
    plan = [
        ("examples/tax_passing", "PASS"),
        ("examples/hollow_test", "FAIL"),
        ("examples/hardcoded_fee", "REVIEW"),
    ]
    for rel, label in plan:
        repo = ROOT / rel
        proc = run(repo, "check", "--since", "", "--jobs", "4")
        m = json.loads(proc.stdout)
        t = m["tests"]
        mu = m["mutants"]
        lines = [
            f"verdict: {m['verdict']}  (exit {proc.returncode})",
            f"tests: {t['passed']} passed, {t['failed']} failed, {t['skipped']} skipped | tamper: {len(t['tamper'])}",
            f"mutation: {mu['killed']} killed / {mu['survived']} survived (MKR {mu['mkr']})",
            f"oracle: {m['oracle'].get('mode')} agreement={m['oracle'].get('agreement')} | stubs: {len(m['stubs'])}",
        ]
        if m.get("contract"):
            lines.append("contract: " + " ".join(f"{c['id']} {c['status']}" for c in m["contract"]["criteria"]))
        if t.get("tamper"):
            lines.append("tamper: " + t["tamper"][0][:90])
        for reason in m["reasons"][:2]:
            lines.append("reason: " + reason[:100])
        bundle = repo / ".doneproof" / "runs" / m["run_id"] / "bundle.zip"
        stages.append((f"$ cd {rel} && doneproof check --since \"\"   # expected {label}", lines))
        if label == "PASS":
            v = run(repo, "verify", str(bundle))
            vj = json.loads(v.stdout)
            vlines = [
                f"status: {vj['status']}  (exit {v.returncode})",
                f"signature_verified: {vj['signature_verified']} | artifacts: {vj['artifact_count']}",
                f"replay: exit {vj['replayed_commands'][0]['actual_exit']} == {vj['replayed_commands'][0]['expected_exit']} | stdout hash matches: {vj['replayed_commands'][0]['ok']}",
            ]
            stages.append((f"$ doneproof verify {rel}/.doneproof/runs/<run_id>/bundle.zip", vlines))
            tmp = Path(tempfile.mkdtemp(prefix="doneproof-gif-"))
            try:
                bad = tmp / "bundle.zip"
                data = bytearray(bundle.read_bytes())
                data[len(data) // 2] ^= 1
                bad.write_bytes(bytes(data))
                vt = run(repo, "verify", str(bad))
                vtj = json.loads(vt.stdout)
                stages.append((
                    "$ doneproof verify tampered_bundle.zip   # one byte flipped",
                    [f"status: {vtj['status']}  (exit {vt.returncode})", "reason: " + vtj["reasons"][0][:95]],
                ))
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    return stages


def draw_frame(stage_title: str, lines: list[str], revealed: int) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((18, 18, W - 18, H - 18), radius=14, fill=BG2, outline=(48, 54, 61), width=2)
    for i, color in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
        d.ellipse((42 + i * 26, 38, 58 + i * 26, 54), fill=color)
    d.text((140, 35), "DoneProof - executable completion evidence", font=FONT_SMALL, fill=MUTED)
    d.line((18, 74, W - 18, 74), fill=(48, 54, 61), width=1)

    y = 94
    d.text((44, y), stage_title[:100], font=FONT_B, fill=CYAN)
    y += 42
    for idx, line in enumerate(lines):
        if idx >= revealed:
            break
        color = FG
        low = line.lower()
        if line.startswith("verdict:"):
            color = GREEN if "pass" in low else RED if "fail" in low else YELLOW
        elif line.startswith("status:"):
            color = GREEN if "verified" in low and "unsigned" not in low else (YELLOW if "unsigned" in low else RED)
        elif line.startswith(("reason:", "tamper:")):
            color = YELLOW
        d.text((48, y), line[:108], font=FONT, fill=color)
        y += 32
    if revealed < len(lines):
        d.rectangle((48, y + 2, 60, y + 20), fill=FG)
    d.text((44, H - 52), "Real runs: examples/tax_passing (PASS) | hollow_test (FAIL) | hardcoded_fee (REVIEW) | verify", font=FONT_SMALL, fill=MUTED)
    return img


def main() -> int:
    stages = collect_stages()
    frames: list[Image.Image] = []
    durations: list[int] = []
    # title frame
    frames.append(draw_frame("$ pip install -e .   # then watch real checks", [
        "DoneProof verifies completion claims with executed evidence, not prose.",
        "PASS = 0 | FAIL = 1 | REVIEW = 2 | config error = 3",
    ], 2))
    durations.append(900)
    for title, lines in stages:
        for shown in range(1, len(lines) + 1):
            frames.append(draw_frame(title, lines, shown))
            durations.append(520 if shown < len(lines) else 1100)
    total_ms = sum(durations)
    frames[0].save(OUT, save_all=True, append_images=frames[1:], duration=durations, loop=0, optimize=True)
    print(f"wrote {OUT} with {len(frames)} frames, {total_ms/1000:.1f}s loop")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
