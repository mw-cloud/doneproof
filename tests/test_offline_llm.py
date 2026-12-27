from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from doneproof.contract import new_contract
from doneproof.engine import run_check
from doneproof.util import build_env
from tests.conftest import default_config, write_project


def test_offline_guard_blocks_external_but_allows_loopback(tmp_path: Path) -> None:
    probe = (
        "import socket, sys\n"
        "s = socket.socket()\n"
        "s.settimeout(2)\n"
        "try:\n"
        "    s.connect(('203.0.113.1', 81))\n"
        "    print('CONNECTED')\n"
        "except OSError as exc:\n"
        "    print('BLOCKED' if 'network disabled by DoneProof' in str(exc) else 'OTHER:' + str(exc))\n"
        "finally:\n"
        "    s.close()\n"
        "srv = socket.socket()\n"
        "srv.bind(('127.0.0.1', 0))\n"
        "srv.listen(1)\n"
        "c = socket.create_connection(srv.getsockname(), timeout=2)\n"
        "c.close(); srv.close()\n"
        "print('LOOPBACK_OK')\n"
    )
    env = build_env(tmp_path, offline=True)
    assert env["DONEPROOF_OFFLINE"] == "1"
    proc = subprocess.run([sys.executable, "-c", probe], env=env, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert "BLOCKED" in proc.stdout
    assert "LOOPBACK_OK" in proc.stdout


def test_no_network_flag_enforced_in_check(tmp_path: Path) -> None:
    net_test = (
        "import socket\n\n"
        "def test_external_connection_is_blocked():\n"
        "    sock = socket.socket()\n"
        "    sock.settimeout(2)\n"
        "    try:\n"
        "        sock.connect(('203.0.113.1', 81))\n"
        "    except OSError as exc:\n"
        "        assert 'network disabled by DoneProof' in str(exc)\n"
        "    else:\n"
        "        raise AssertionError('external connection was not blocked')\n"
        "    finally:\n"
        "        sock.close()\n"
    )
    project = write_project(
        tmp_path / "proj", {"logic.py": "def ok():\n    return True\n", "tests/test_net.py": net_test},
        default_config(sign={"enabled": True}),
    )
    result = run_check(project, since="", quick=True, offline=True)
    assert result["verdict"] == "PASS", result
    assert result["commands"][0]["offline"] is True
    assert result["tests"]["passed"] == 1
    from doneproof.verify import verify_bundle

    verification = verify_bundle(result.bundle_path, cwd=project, replay=True)
    assert verification["status"] == "VERIFIED", verification
    assert verification["replayed_commands"][0]["ok"] is True


class _LLMHandler(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        content = (
            "schema: doneproof/contract@1\n"
            "id: llm-draft\n"
            "source: issue.md\n"
            "criteria:\n"
            "  - id: C1\n"
            "    kind: regression\n"
            "    statement: Refunds above 100 require manager approval\n"
            "    test_ref: ''\n"
        )
        payload = json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: object) -> None:
        return


def test_llm_draft_against_real_local_http_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _LLMHandler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _LLMHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}/v1"
        monkeypatch.setenv("DONEPROOF_LLM_API_KEY", "test-fake-key")
        monkeypatch.setenv("DONEPROOF_LLM_BASE_URL", base)
        monkeypatch.setenv("DONEPROOF_LLM_MODEL", "local-test-model")
        issue = tmp_path / "issue.md"
        issue.write_text("# Refund policy\nRefunds above 100 require manager approval.\n", encoding="utf-8")
        out = tmp_path / "contract.yaml"
        contract, warning, used = new_contract(tmp_path, issue, out, no_llm=False, offline=False)
        assert used is True and warning is None
        assert contract["id"] == "llm-draft"
        assert contract["criteria"][0]["statement"].startswith("Refunds above 100")
        assert out.exists() and "llm-draft" in out.read_text(encoding="utf-8")
        assert len(_LLMHandler.seen) == 1
        req = _LLMHandler.seen[0]
        assert req["path"] == "/v1/chat/completions"
        assert req["auth"] == "Bearer test-fake-key"
        assert req["body"]["model"] == "local-test-model"
        assert "Refund policy" in req["body"]["messages"][1]["content"]

        out2 = tmp_path / "contract_offline.yaml"
        contract2, warning2, used2 = new_contract(tmp_path, issue, out2, no_llm=False, offline=True)
        assert used2 is False and warning2 is None
        assert len(_LLMHandler.seen) == 1
        assert contract2["id"] != "llm-draft"
        assert contract2["criteria"]
    finally:
        server.shutdown()
        server.server_close()


def test_llm_failure_falls_back_to_template(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DONEPROOF_LLM_API_KEY", "test-fake-key")
    monkeypatch.setenv("DONEPROOF_LLM_BASE_URL", "http://127.0.0.1:9/v1")
    issue = tmp_path / "issue.md"
    issue.write_text("# Cache\nCache entries expire after 60 seconds.\n", encoding="utf-8")
    contract, warning, used = new_contract(tmp_path, issue, tmp_path / "c.yaml", no_llm=False, offline=False)
    assert used is False
    assert warning and "LLM draft failed" in warning
    assert contract["criteria"]
