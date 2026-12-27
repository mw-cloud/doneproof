from __future__ import annotations

import http.client
import json
import re
import threading
from pathlib import Path

import pytest

from doneproof.ui import create_server, run_from_api, status_payload
from tests.conftest import default_config, parse_json, run_cli, write_project

APP = (
    "def add(a, b):\n"
    "    return a + b\n\n\n"
    "def is_positive(x):\n"
    "    return x > 0\n"
)
TEST = (
    "from logic import add, is_positive\n\n\n"
    "def test_add():\n"
    "    assert add(2, 3) == 5\n"
    "    assert add(-1, 1) == 0\n\n\n"
    "def test_positive():\n"
    "    assert is_positive(1)\n"
    "    assert not is_positive(-1)\n"
)


def _request(port: int, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    conn.request(method, path, body=body, headers=headers or {})
    resp = conn.getresponse()
    data = resp.read()
    out = (resp.status, dict(resp.getheaders()), data)
    conn.close()
    return out


@pytest.fixture
def ui(tmp_path: Path):
    project = write_project(
        tmp_path / "proj",
        {"logic.py": APP, "tests/test_logic.py": TEST},
        default_config(sign={"enabled": True}),
    )
    server = create_server(project, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        yield project, server, port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _token(port: int) -> str:
    status, _, data = _request(port, "GET", "/")
    assert status == 200
    match = re.search(r'name="dp-token" content="([^"]+)"', data.decode("utf-8"))
    assert match
    return match.group(1)


def _post(port: int, payload: dict, token: str):
    return _request(
        port, "POST", "/api/check", json.dumps(payload).encode("utf-8"),
        {"Content-Type": "application/json", "X-DoneProof-Token": token},
    )


def test_ui_serves_page_and_empty_status(ui) -> None:
    project, server, port = ui
    status, headers, body = _request(port, "GET", "/")
    html = body.decode("utf-8")
    assert status == 200
    assert headers["Content-Security-Policy"].startswith("default-src 'none'")
    assert "DoneProof — evidence docket" in html
    assert "Chain of custody" in html
    assert "https://" not in html and "http://" not in html
    assert server.token in html
    assert server.token not in "".join(v for k, v in headers.items())

    status, _, data = _request(port, "GET", "/api/status")
    payload = json.loads(data)
    assert status == 200
    assert payload["project"] == "proj"
    assert payload["initialized"] is True
    assert payload["latest"] is None and payload["runs"] == []


def test_ui_actions_require_token_and_validate_payload(ui) -> None:
    project, server, port = ui
    body = json.dumps({"action": "check", "mode": "quick"}).encode("utf-8")
    status, _, _ = _request(port, "POST", "/api/check", body, {"Content-Type": "application/json"})
    assert status == 403
    status, _, _ = _request(
        port, "POST", "/api/check", body,
        {"Content-Type": "application/json", "X-DoneProof-Token": "wrong"},
    )
    assert status == 403

    token = _token(port)
    status, _, data = _request(port, "POST", "/api/check", body, {"X-DoneProof-Token": token})
    assert status == 415
    status, _, data = _post(port, {"action": "check", "mode": "turbo"}, token)
    assert status == 400 and "mode" in json.loads(data)["error"]
    status, _, data = _post(port, {"action": "check", "mode": "quick", "max_mutants": 0}, token)
    assert status == 400
    status, _, data = _post(port, {"action": "check", "mode": "quick", "max_mutants": True}, token)
    assert status == 400
    status, _, data = _post(port, {"action": "check", "mode": "quick", "agent_message": "x" * 10001}, token)
    assert status == 400
    status, _, data = _post(port, {"action": "launch"}, token)
    assert status == 400
    status, _, data = _post(port, {"action": "verify", "run": "../../etc"}, token)
    assert status == 400
    status, _, data = _post(port, {"action": "verify", "run": "0" * 26}, token)
    assert status == 404
    status, _, _ = _request(port, "GET", "/api/run?run=../../x")
    assert status == 400
    status, _, _ = _request(port, "GET", "/api/nope")
    assert status == 404
    status, _, _ = _request(port, "POST", "/other", b"{}", {"Content-Type": "application/json"})
    assert status == 404
    assert not list((project / ".doneproof" / "runs").glob("*")) if (project / ".doneproof" / "runs").exists() else True


def test_ui_quick_check_with_claim_then_verify_bundle_and_run_endpoints(ui) -> None:
    project, server, port = ui
    token = _token(port)
    status, _, data = _post(
        port, {"action": "check", "mode": "quick", "agent_message": "All tests pass and the bug is fixed."}, token
    )
    assert status == 200, data
    body = json.loads(data)
    manifest = body["manifest"]
    run_id = manifest["run_id"]
    assert manifest["verdict"] == "FAIL"
    assert manifest["tests"]["passed"] == 2
    assert manifest["quick"] is True
    assert any(c["kind"] == "fixed" and not c["supported"] for c in manifest["claims"])
    assert (project / ".doneproof" / "runs" / run_id / "bundle.zip").is_file()

    status, _, data = _request(port, "GET", "/api/status")
    status_payload_data = json.loads(data)
    assert status_payload_data["latest"]["run_id"] == run_id
    assert status_payload_data["runs"][0]["run_id"] == run_id
    assert status_payload_data["runs"][0]["verdict"] == "FAIL"
    assert status_payload_data["runs"][0]["bundle"] is True

    status, _, data = _request(port, "GET", f"/api/run?run={run_id}")
    assert status == 200 and json.loads(data)["manifest"]["run_id"] == run_id
    status, headers, data = _request(port, "GET", f"/api/report?run={run_id}")
    assert status == 200 and "text/html" in headers["Content-Type"]
    assert run_id in data.decode("utf-8")

    status, _, data = _post(port, {"action": "verify", "run": run_id}, token)
    assert status == 200, data
    verify = json.loads(data)["verify"]
    assert verify["status"] == "VERIFIED", verify
    assert verify["signature_verified"] is True
    assert verify["replayed_commands"] and verify["replayed_commands"][0]["ok"] is True

    # A second quick check without a claim passes and is listed first in history.
    status, _, data = _post(port, {"action": "check", "mode": "quick"}, token)
    assert status == 200
    assert json.loads(data)["manifest"]["verdict"] == "PASS"
    status, _, data = _request(port, "GET", "/api/status")
    runs = json.loads(data)["runs"]
    assert len(runs) == 2 and runs[0]["verdict"] == "PASS"
    assert runs[1]["run_id"] == run_id


def test_ui_rejects_concurrent_action(ui) -> None:
    project, server, port = ui
    token = _token(port)
    assert server.action_lock.acquire(blocking=False)
    try:
        status, _, data = _post(port, {"action": "check", "mode": "quick"}, token)
    finally:
        server.action_lock.release()
    assert status == 409 and "already running" in json.loads(data)["error"]


def test_ui_run_from_api_direct_and_uninitialized_status(tmp_path: Path) -> None:
    bare = tmp_path / "bare"
    bare.mkdir()
    payload = status_payload(bare)
    assert payload["initialized"] is False and payload["latest"] is None
    project = write_project(tmp_path / "p", {"logic.py": "x = 1\n", "tests/test_x.py": "def test_x():\n    assert True\n"})
    status, body = run_from_api(project, {"action": "check", "mode": "quick"})
    assert status == 200 and body["manifest"]["verdict"] == "PASS"
    status, body = run_from_api(project, {"action": "verify", "run": body["manifest"]["run_id"]})
    assert status == 200 and body["verify"]["status"] in {"VERIFIED", "VERIFIED_UNSIGNED"}
    assert run_from_api(project, {"action": "nope"})[0] == 400


def test_ui_cli_help_and_bad_port(tmp_path: Path) -> None:
    proc = run_cli(tmp_path, "ui", "--help")
    assert proc.returncode == 0 and "--no-open" in proc.stdout
    proc = run_cli(tmp_path, "ui", "--port", "70000", "--no-open")
    assert proc.returncode == 3


def test_ui_early_error_responses_drain_request_body(ui) -> None:
    _project, _server, port = ui
    body = json.dumps({"action": "check", "mode": "quick", "pad": "x" * 2000}).encode("utf-8")
    for _ in range(8):
        status, _, data = _request(port, "POST", "/api/check", body, {"Content-Type": "application/json"})
        assert status == 403, data
        status, _, data = _request(
            port, "POST", "/api/check", body, {"Content-Type": "text/plain", "X-DoneProof-Token": _token(port)},
        )
        assert status == 415, data
    token = _token(port)
    status, _, data = _request(
        port, "POST", "/api/check", b"{not json", {"Content-Type": "application/json", "X-DoneProof-Token": token},
    )
    assert status == 400 and "invalid JSON" in json.loads(data)["error"]
    huge = b'{"pad":"' + b"x" * (70 * 1024) + b'"}'
    status, _, data = _request(
        port, "POST", "/api/check", huge, {"Content-Type": "application/json", "X-DoneProof-Token": token},
    )
    assert status == 413, data


def test_ui_non_ascii_token_is_rejected_without_crashing(ui) -> None:
    project, server, port = ui
    status, headers, body = _request(
        port, "POST", "/api/check", b'{"action":"check"}',
        {"Content-Type": "application/json", "X-DoneProof-Token": "tökén"},
    )
    assert status == 403 and b"invalid UI token" in body
