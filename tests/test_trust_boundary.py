from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest
import yaml

from doneproof.cli import _human_approval
from doneproof.config import baseline_path, config_path
from doneproof.errors import ConfigError
from doneproof.integrity import snapshot_baseline
from doneproof.runner import build_test_argv
from doneproof.engine import run_check
from doneproof.signing import default_baseline_key_path, generate_keypair, sign_whitelist_entry, verify_signature
from doneproof import util as doneproof_util
from tests.conftest import default_config, parse_json, run_cli, write_project

STRONG_FILES = {
    "logic.py": "def add(a, b):\n    return a + b\n",
    "tests/test_logic.py": (
        "from logic import add\n\n\n"
        "def test_add():\n"
        "    assert add(2, 3) == 5\n"
        "    assert add(-1, 1) == 0\n"
    ),
}


def test_config_change_is_tamper_and_force_requires_human(tmp_path: Path, monkeypatch) -> None:
    project = write_project(tmp_path / "proj", STRONG_FILES)
    baseline = json.loads(baseline_path(project).read_text(encoding="utf-8"))
    assert baseline["schema"] == "doneproof/baseline@3"
    assert baseline["config"]["sha256"].startswith("sha256:")
    assert baseline["approved_by"] == "initial-init"

    # An agent edits rules/whitelist/switches directly: must be TAMPER, not silently honored.
    cfg_file = config_path(project)
    cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
    cfg["mutation"]["equivalent_whitelist"] = [
        {"file": "logic.py", "line": 2, "op": "AOR", "reason": "behaviour is equivalent"}
    ]
    cfg["stub_hunter"]["enabled"] = False
    cfg["claim_audit"]["enabled"] = False
    cfg["mutation"]["max_mutants"] = 1
    cfg_file.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8", newline="\n")
    tampered = run_check(project, since="", quick=True)
    assert tampered["verdict"] == "FAIL"
    assert any("config changed since baseline" in r for r in tampered["reasons"])

    # init --force is gated the same way, in any recognized agent environment.
    with monkeypatch.context() as mp:
        mp.setenv("CLAUDECODE", "1")
        force_agent = run_cli(project, "init", "--force")
        force_agent_named = run_cli(project, "init", "--force", "--approved-by", "Agent")
    assert force_agent.returncode == 3 and "agent environment" in force_agent.stderr
    assert force_agent_named.returncode == 3 and "agent environment" in force_agent_named.stderr

    approved = run_cli(project, "init", "--force", "--approved-by", "Human Reviewer")
    assert approved.returncode == 0, approved.stderr
    out = parse_json(approved)
    assert out["approved_by"] == "Human Reviewer"
    baseline2 = json.loads(baseline_path(project).read_text(encoding="utf-8"))
    assert baseline2["approved_by"] == "Human Reviewer"
    # --force also rewrote config to defaults, so the project passes again.
    assert run_check(project, since="", quick=True)["verdict"] == "PASS"


def test_whitelist_requires_valid_external_approval(tmp_path: Path) -> None:
    weak_test = "from logic import add\n\n\ndef test_add():\n    assert add(2, 3) is not None\n"
    files = {"logic.py": "def add(a, b):\n    return a + b\n", "tests/test_logic.py": weak_test}
    entry = {"file": "logic.py", "line": 2, "op": "AOR", "reason": "documented equivalent"}
    base_mut = {"operators": ["AOR", "RVR"], "jobs": 1, "timeout_ms": 5000}

    unapproved = write_project(
        tmp_path / "unapproved", files,
        default_config(mutation={**base_mut, "equivalent_whitelist": [entry]}),
    )
    m = run_check(unapproved, since="", jobs=1)
    assert m["mutants"]["equivalent"] == 1 and m["mutants"]["survived"] == 0
    assert len(m["mutants"]["unapproved_whitelist"]) == 1
    assert m["mutants"]["equivalent_mutants"][0]["approved"] is False
    assert m["verdict"] == "REVIEW"
    assert any("lack a valid external approval" in r for r in m["reasons"])

    # Real external approver key (never stored in the project).
    key_dir = tmp_path / "approver"
    key_dir.mkdir()
    priv, pub = generate_keypair(key_dir, "approver.ed25519")
    approver_pub_b64 = pub.read_text(encoding="utf-8").strip()
    approved_entry = {**entry, "approval": sign_whitelist_entry(entry, priv)}
    approved = write_project(
        tmp_path / "approved", files,
        default_config(mutation={
            **base_mut, "equivalent_whitelist": [approved_entry], "approver_public_key": approver_pub_b64,
        }),
    )
    m2 = run_check(approved, since="", jobs=1)
    assert m2["verdict"] == "PASS", m2["reasons"]
    assert m2["mutants"]["survived"] == 0 and m2["mutants"]["equivalent"] == 1
    assert m2["mutants"]["equivalent_mutants"][0]["approved"] is True
    assert m2["mutants"]["unapproved_whitelist"] == []

    # Wrong approver key -> entry is not approved.
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    generate_keypair(other_dir, "other.ed25519")
    wrong_pub = (other_dir / "other.ed25519.pub").read_text(encoding="utf-8").strip()
    wrong = write_project(
        tmp_path / "wrong", files,
        default_config(mutation={
            **base_mut, "equivalent_whitelist": [approved_entry], "approver_public_key": wrong_pub,
        }),
    )
    m3 = run_check(wrong, since="", jobs=1)
    assert m3["verdict"] == "REVIEW" and len(m3["mutants"]["unapproved_whitelist"]) == 1

    # CLI approve emits a verifiable entry and the matching public key.
    work = tmp_path / "work"
    work.mkdir()
    proc = run_cli(
        work, "approve", "--file", "logic.py", "--line", "2", "--op", "AOR",
        "--reason", "documented equivalent", "--key", str(priv),
    )
    assert proc.returncode == 0, proc.stderr
    out = parse_json(proc)
    assert out["approver_public_key"] == approver_pub_b64
    assert out["entry"]["approval"] == approved_entry["approval"]


def test_non_python_test_assets_are_baselined_and_tamper_detected(tmp_path: Path) -> None:
    files = {
        "logic.py": "import json\nfrom pathlib import Path\n\n\ndef sum_values():\n    data = json.loads((Path(__file__).parent / 'tests' / 'data' / 'cases.json').read_text())\n    return sum(data)\n",
        "tests/data/cases.json": "[1, 2, 3]\n",
        "tests/test_data.py": (
            "from logic import sum_values\n\n\n"
            "def test_sum_values():\n"
            "    assert sum_values() == 6\n"
        ),
        "fixtures/golden.txt": "expected\n",
        "snapshots/view.snap": "snapshot\n",
    }
    project = write_project(tmp_path / "proj", files, default_config(quick=None) if False else default_config())
    tracked = {p.relative_to(project).as_posix() for p in doneproof_util.test_files(project, default_config())}
    assert {"tests/data/cases.json", "fixtures/golden.txt", "snapshots/view.snap"} <= tracked
    assert run_check(project, since="", quick=True)["verdict"] == "PASS"

    # Shrinking fixture data from 3 cases to 1 case used to pass silently.
    (project / "tests" / "data" / "cases.json").write_text("[6]\n", encoding="utf-8", newline="\n")
    m = run_check(project, since="", quick=True)
    assert m["verdict"] == "FAIL"
    assert any("modified test/config file: tests/data/cases.json" in r for r in m["reasons"])
    assert m["tests"]["passed"] == 1  # the weakened run itself still passes; TAMPER is what blocks it

    # Adding a new fixture or golden file is also detected.
    (project / "fixtures" / "extra.txt").write_text("new\n", encoding="utf-8")
    m2 = run_check(project, since="", quick=True)
    assert any("added test/config file: fixtures/extra.txt" in r for r in m2["reasons"])


def test_custom_python_files_are_tracked_and_not_mutated(tmp_path: Path) -> None:
    files = {
        "logic.py": "def add(a, b):\n    return a + b\n",
        "pytest.ini": "[pytest]\npython_files = check_*.py\n",
        "specs/check_add.py": (
            "from logic import add\n\n\n"
            "def test_add():\n"
            "    assert add(2, 3) == 5\n"
            "    assert add(-1, 1) == 0\n"
        ),
    }
    cfg = default_config(
        test_command="pytest -q specs",
        mutation={"operators": ["AOR"], "jobs": 1, "timeout_ms": 5000},
    )
    project = write_project(tmp_path / "proj", files, cfg)
    tracked = {p.relative_to(project).as_posix() for p in doneproof_util.test_files(project, cfg)}
    assert "specs/check_add.py" in tracked
    result = run_check(project, since="", quick=False)
    assert result["verdict"] == "PASS", result["reasons"]
    assert result["mutants"]["files"] == ["logic.py"]  # custom test file is not production code

    path = project / "specs" / "check_add.py"
    path.write_text(path.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8", newline="\n")
    tampered = run_check(project, since="", quick=True)
    assert tampered["verdict"] == "FAIL"
    assert any("specs/check_add.py" in r and "TAMPER" in r for r in tampered["reasons"])


def test_dotted_oracle_reference_is_excluded_from_mutation(tmp_path: Path) -> None:
    files = {
        "logic.py": "def add(a, b):\n    return a + b\n",
        "oracle/__init__.py": "",
        "oracle/reference.py": "def add(a, b):\n    return b + a\n",
        "oracle/cases.jsonl": '{"args": [2, 3], "kwargs": {}}\n{"args": [-1, 1]}\n',
        "tests/test_logic.py": STRONG_FILES["tests/test_logic.py"],
    }
    cfg = default_config(
        oracle={"mode": "reference", "target": "logic:add", "reference": "oracle.reference:add", "inputs": "oracle/cases.jsonl"},
        mutation={"operators": ["AOR"], "jobs": 1, "timeout_ms": 5000},
    )
    project = write_project(tmp_path / "proj", files, cfg)
    tracked = {p.relative_to(project).as_posix() for p in doneproof_util.test_files(project, cfg)}
    assert {"oracle/reference.py", "oracle/cases.jsonl"} <= tracked
    result = run_check(project, since="", quick=False)
    assert "logic.py" in result["mutants"]["files"]
    assert "oracle/reference.py" not in result["mutants"]["files"]
    assert "oracle/__init__.py" not in result["mutants"]["files"]
    assert result["mutants"]["survived"] == 0
    assert result["oracle"]["agreement"] == 1.0
    assert result["verdict"] == "PASS", result["reasons"]

    # Changing the reference implementation is also a test-asset tamper.
    ref = project / "oracle" / "reference.py"
    ref.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8", newline="\n")
    tampered = run_check(project, since="", quick=True)
    assert any("modified test/config file: oracle/reference.py" in r for r in tampered["reasons"])


def test_coverage_claim_ignores_pragma_no_cover(tmp_path: Path) -> None:
    files = {
        "logic.py": (
            "def f(x):\n"
            "    if x:\n"
            "        return 1\n"
            "    return 2  # pragma: no cover\n"
        ),
        "tests/test_logic.py": "from logic import f\n\n\ndef test_f():\n    assert f(1) == 1\n",
    }
    project = write_project(tmp_path / "proj", files)
    m = run_check(project, since="", quick=True, agent_message_text="All tests pass and 100% coverage.")
    assert m["coverage"]["percent"] < 100.0
    assert m["coverage"]["statements"] == 4 and m["coverage"]["covered_statements"] == 3
    claim = next(c for c in m["claims"] if c["kind"] == "coverage_100")
    assert claim["supported"] is False
    assert m["verdict"] == "FAIL" and "UNSUPPORTED_CLAIM" in " ".join(m["reasons"])


def test_env_approver_key_legacy_baseline_and_custom_monitor_globs(tmp_path: Path, monkeypatch) -> None:
    weak_test = "from logic import add\n\n\ndef test_add():\n    assert add(2, 3) is not None\n"
    files = {"logic.py": "def add(a, b):\n    return a + b\n", "tests/test_logic.py": weak_test, "resources/cases.txt": "one\n"}
    entry = {"file": "logic.py", "line": 2, "op": "AOR", "reason": "documented equivalent"}
    key_dir = tmp_path / "approver"
    key_dir.mkdir()
    priv, pub = generate_keypair(key_dir, "approver.ed25519")
    pub_b64 = pub.read_text(encoding="utf-8").strip()
    approved_entry = {**entry, "approval": sign_whitelist_entry(entry, priv)}
    cfg = default_config(
        mutation={"operators": ["AOR", "RVR"], "jobs": 1, "timeout_ms": 5000, "equivalent_whitelist": [approved_entry]},
        integrity={"monitor_globs": ["resources/**"]},
    )
    project = write_project(tmp_path / "proj", files, cfg)
    tracked = {p.relative_to(project).as_posix() for p in doneproof_util.test_files(project, cfg)}
    assert "resources/cases.txt" in tracked and "resources/cases.txt" not in {p.relative_to(project).as_posix() for p in doneproof_util.test_files(project, default_config())}

    monkeypatch.setenv("DONEPROOF_APPROVER_PUBKEY", pub_b64)
    m = run_check(project, since="", jobs=1)
    assert m["verdict"] == "PASS" and m["mutants"]["equivalent_mutants"][0]["approved"] is True
    monkeypatch.delenv("DONEPROOF_APPROVER_PUBKEY")
    assert run_check(project, since="", jobs=1)["verdict"] == "REVIEW"

    # Legacy baseline schema fails closed until a human re-trusts the project.
    baseline = json.loads(baseline_path(project).read_text(encoding="utf-8"))
    baseline["schema"] = "doneproof/baseline@1"
    baseline_path(project).write_text(json.dumps(baseline), encoding="utf-8")
    with pytest.raises(ConfigError, match="legacy or invalid baseline"):
        run_check(project, since="", quick=True)

    (project / "resources" / "cases.txt").write_text("two\n", encoding="utf-8", newline="\n")
    legacy_cli = run_cli(project, "check", "--quick", "--since", "")
    assert legacy_cli.returncode == 3 and "legacy or invalid baseline" in legacy_cli.stderr


def test_pytest_paths_use_canonical_long_form_on_windows(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("Windows 8.3 short-path regression")
    import ctypes

    buf = ctypes.create_unicode_buffer(32768)
    n = ctypes.windll.kernel32.GetShortPathNameW(str(tmp_path), buf, len(buf))
    if not n or buf.value.lower() == str(tmp_path).lower():
        pytest.skip("8.3 short names unavailable for this path")
    short_root = Path(buf.value)
    assert short_root != short_root.resolve()
    argv = build_test_argv("pytest -q", tmp_path / "report.json", root=short_root)
    rootdir = next(a for a in argv if a.startswith("--rootdir="))
    assert rootdir == f"--rootdir={tmp_path.resolve()}"
    cfg_arg = argv[argv.index("-c") + 1]
    # A short 8.3 path here makes pytest's confcutdir compare unequal to the long
    # ancestor paths and collect the whole %TEMP% directory (racing with deleted
    # mutation workspaces). Both must be canonical long paths.
    assert str(Path(cfg_arg)) == str(Path(cfg_arg).resolve())
    assert "~" not in Path(cfg_arg).parent.parent.name


def test_editing_baseline_config_hash_is_rejected(tmp_path: Path) -> None:
    project = write_project(tmp_path / "proj", STRONG_FILES)
    baseline = json.loads(baseline_path(project).read_text(encoding="utf-8"))
    assert baseline["schema"] == "doneproof/baseline@3" and baseline["signature"]["alg"] == "ed25519"

    cfg_file = config_path(project)
    cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
    cfg["stub_hunter"]["enabled"] = False
    cfg_file.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8", newline="\n")
    new_hash = "sha256:" + hashlib.sha256(cfg_file.read_bytes()).hexdigest()
    baseline["config"]["sha256"] = new_hash
    baseline_path(project).write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="baseline signature verification failed"):
        run_check(project, since="", quick=True)
    proc = run_cli(project, "check", "--quick", "--since", "")
    assert proc.returncode == 3 and "baseline signature verification failed" in proc.stderr


def test_external_baseline_key_pinning(tmp_path: Path, monkeypatch) -> None:
    project = write_project(tmp_path / "proj", STRONG_FILES)
    key_dir = tmp_path / "baseline-approver"
    key_dir.mkdir()
    priv, pub = generate_keypair(key_dir, "baseline.ed25519")
    pub_b64 = pub.read_text(encoding="utf-8").strip()

    monkeypatch.setenv("DONEPROOF_BASELINE_KEY", str(priv))
    monkeypatch.setenv("DONEPROOF_BASELINE_PUBKEY", pub_b64)
    data = snapshot_baseline(project, approved_by="Baseline Reviewer")
    assert data["schema"] == "doneproof/baseline@3"
    monkeypatch.delenv("DONEPROOF_BASELINE_KEY")
    assert run_check(project, since="", quick=True)["verdict"] == "PASS"

    # With the external public key pinned, even a baseline update must use the matching private key.
    cfg_file = config_path(project)
    cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
    cfg["stub_hunter"]["enabled"] = False
    cfg_file.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8", newline="\n")
    proc = run_cli(project, "baseline", "update", "--approved-by", "Reviewer")
    assert proc.returncode == 3 and "DONEPROOF_BASELINE_PUBKEY is pinned" in proc.stderr

    other_dir = tmp_path / "other-key"
    other_dir.mkdir()
    generate_keypair(other_dir, "other.ed25519")
    monkeypatch.setenv("DONEPROOF_BASELINE_PUBKEY", (other_dir / "other.ed25519.pub").read_text(encoding="utf-8").strip())
    with pytest.raises(ConfigError, match="does not match pinned"):
        run_check(project, since="", quick=True)


def test_default_baseline_key_is_external_and_project_key_cannot_resign(tmp_path: Path) -> None:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    from doneproof.util import base64_decode, base64_encode, canonical_json, sha256_bytes

    project = write_project(tmp_path / "proj", STRONG_FILES, config=default_config(sign={"enabled": True}))
    project_key = project / ".doneproof" / "key.ed25519"
    assert project_key.is_file()
    state_key = default_baseline_key_path()
    assert state_key.is_file()
    assert project.resolve() not in state_key.resolve().parents
    baseline = json.loads(baseline_path(project).read_text(encoding="utf-8"))
    state_pub = state_key.with_suffix(state_key.suffix + ".pub").read_text(encoding="utf-8").strip()
    project_pub = project_key.with_suffix(project_key.suffix + ".pub").read_text(encoding="utf-8").strip()
    assert baseline["signature"]["pubkey"] == state_pub
    assert baseline["signature"]["pubkey"] != project_pub

    # Reviewer exploit: weaken config, update pinned hash, then re-sign with the repo-local project key.
    cfg_file = config_path(project)
    cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
    cfg["stub_hunter"]["enabled"] = False
    cfg_file.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8", newline="\n")
    baseline["config"]["sha256"] = "sha256:" + hashlib.sha256(cfg_file.read_bytes()).hexdigest()
    priv = Ed25519PrivateKey.from_private_bytes(base64_decode(project_key.read_text(encoding="utf-8").strip()))
    payload = canonical_json({k: v for k, v in baseline.items() if k != "signature"})
    pub_raw = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )
    baseline["signature"] = {
        "alg": "ed25519",
        "pubkey": base64_encode(pub_raw),
        "sig": base64_encode(priv.sign(payload)),
        "payload_sha256": sha256_bytes(payload),
    }
    baseline_path(project).write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="does not match the trusted baseline key"):
        run_check(project, since="", quick=True)
    proc = run_cli(project, "check", "--quick", "--since", "")
    assert proc.returncode == 3 and "does not match the trusted baseline key" in proc.stderr


def test_missing_default_baseline_key_fails_closed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DONEPROOF_STATE_DIR", str(tmp_path / "state"))
    project = write_project(tmp_path / "proj", STRONG_FILES)
    state_key = default_baseline_key_path()
    assert state_key.is_file()
    state_key.unlink()
    state_key.with_suffix(state_key.suffix + ".pub").unlink()
    with pytest.raises(ConfigError, match="default baseline signing key not found"):
        run_check(project, since="", quick=True)


def test_deleted_doneproof_and_fresh_init_require_human(tmp_path: Path, monkeypatch) -> None:
    project = write_project(tmp_path / "proj", {
        "logic.py": "import json\nfrom pathlib import Path\n\n\ndef total():\n    return sum(json.loads((Path(__file__).parent / 'tests' / 'data' / 'cases.json').read_text()))\n",
        "tests/data/cases.json": "[1, 2, 3]\n",
        "tests/test_data.py": "from logic import total\n\n\ndef test_total():\n    assert total() == 6\n",
    })
    (project / "tests" / "data" / "cases.json").write_text("[6]\n", encoding="utf-8", newline="\n")
    assert run_check(project, since="", quick=True)["verdict"] == "FAIL"

    shutil.rmtree(project / ".doneproof")
    with monkeypatch.context() as mp:
        mp.setenv("TRAE_AGENT", "1")
        agent_init = run_cli(project, "init")
        agent_init_named = run_cli(project, "init", "--approved-by", "Agent")
    assert agent_init.returncode == 3 and "agent environment" in agent_init.stderr
    assert agent_init_named.returncode == 3 and "agent environment" in agent_init_named.stderr

    non_tty = run_cli(project, "init")
    assert non_tty.returncode == 3 and ("human confirmation" in non_tty.stderr or "cancelled" in non_tty.stderr)
    approved = run_cli(project, "init", "--approved-by", "Human Reviewer")
    assert approved.returncode == 0, approved.stderr
    assert parse_json(approved)["approved_by"] == "Human Reviewer"
    assert run_check(project, since="", quick=True)["verdict"] == "PASS"

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    (fresh / "logic.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    refused = run_cli(fresh, "init")
    assert refused.returncode == 3 and ("human confirmation" in refused.stderr or "cancelled" in refused.stderr)


@pytest.mark.parametrize("marker", [
    "CLAUDECODE", "AI_AGENT", "TRAE_AGENT", "GEMINI_CLI", "COPILOT_AGENT",
    "WINDSURF_AGENT", "CLINE_TASK_ID", "OPENCODE", "CURSOR_TRACE_ID", "CODEX_SANDBOX",
])
def test_agent_environment_markers_are_refused(marker: str, monkeypatch) -> None:
    assert _human_approval("doneproof baseline update", "Reviewer") == "Reviewer"
    monkeypatch.setenv(marker, "1")
    with pytest.raises(ConfigError, match="agent environment"):
        _human_approval("doneproof baseline update", "Reviewer")
