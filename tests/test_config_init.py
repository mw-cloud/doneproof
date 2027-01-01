from __future__ import annotations

from pathlib import Path

import pytest

from conftest import default_config, write_project
from doneproof.config import (
    ALL_OPERATORS,
    baseline_path,
    config_path,
    init_project,
    load_config,
    validate_config,
)
from doneproof.errors import ConfigError
from doneproof.util import canonical_json, normalize_output, sha256_text
from doneproof import __version__


def test_init_creates_files_and_is_idempotent(tmp_path: Path):
    cfg = default_config(test_command="pytest -q tests", sign={"enabled": True})
    root = write_project(tmp_path, {"tests/test_x.py": "def test_ok():\n    assert True\n"}, cfg)
    cfg = config_path(root)
    cfg.write_text(cfg.read_text(encoding="utf-8") + "# custom comment\n", encoding="utf-8")
    key_before = (root / ".doneproof" / "key.ed25519").read_bytes()
    result = init_project(root)
    assert cfg.read_text(encoding="utf-8").endswith("# custom comment\n")
    assert (root / ".doneproof" / "key.ed25519").read_bytes() == key_before
    assert any("skipped" in k for k in result)
    assert baseline_path(root).is_file()
    assert (root / ".doneproof" / "key.ed25519.pub").is_file()


def test_init_force_rewrites_config_and_baseline_but_keeps_key(tmp_path: Path):
    root = write_project(tmp_path, {"tests/test_x.py": "def test_ok():\n    assert True\n"}, default_config(sign={"enabled": True}))
    cfg = config_path(root)
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("HEAD~1", "main"), encoding="utf-8")
    key_before = (root / ".doneproof" / "key.ed25519").read_bytes()
    result = init_project(root, force=True)
    assert "since: HEAD~1" in cfg.read_text(encoding="utf-8")
    assert (root / ".doneproof" / "key.ed25519").read_bytes() == key_before
    assert any("config.yaml" in p for p in result["created"])


def test_init_default_sign_creates_key_entries(tmp_path: Path):
    cfg = default_config()
    cfg["sign"]["enabled"] = True
    root = write_project(tmp_path, {"tests/test_x.py": "def test_ok():\n    assert True\n"}, cfg)
    assert (root / ".doneproof" / "key.ed25519").is_file()
    assert (root / ".doneproof" / "key.ed25519.pub").is_file()


def test_init_rejects_bad_language_and_missing_dir(tmp_path: Path):
    with pytest.raises(ConfigError):
        init_project(tmp_path / "missing")
    root = tmp_path / "ok"
    root.mkdir()
    (root / ".doneproof").mkdir()
    with pytest.raises(ConfigError):
        init_project(root, lang="rust")


def test_init_accepts_javascript_language(tmp_path: Path):
    root = tmp_path / "js"
    root.mkdir()
    init_project(root, lang="javascript")
    cfg = load_config(root)
    assert cfg["language"] == "javascript"
    assert cfg["test_command"] == "npm test"


def test_load_config_requires_init(tmp_path: Path):
    with pytest.raises(ConfigError):
        load_config(tmp_path)


@pytest.mark.parametrize("mutate, message", [
    (lambda c: c.update(schema="wrong"), "schema"),
    (lambda c: c.update(language="rust"), "language"),
    (lambda c: c.update(test_command=""), "test_command"),
    (lambda c: c.update(since=123), "since"),
    (lambda c: c.update(contract_path=5), "contract_path"),
    (lambda c: c.update(mutation="bad"), "mutation"),
    (lambda c: c["mutation"].update(operators=[]), "operators"),
    (lambda c: c["mutation"].update(operators=["AOR", "NOPE"]), "operators"),
    (lambda c: c["mutation"].update(operators=["AOR", "AOR"]), "duplicates"),
    (lambda c: c["mutation"].update(max_mutants=0), "max_mutants"),
    (lambda c: c["mutation"].update(timeout_ms=True), "timeout_ms"),
    (lambda c: c["mutation"].update(jobs=-1), "jobs"),
    (lambda c: c["mutation"].update(exclude="tests"), "exclude"),
    (lambda c: c["mutation"].update(exclude=[1]), "exclude"),
    (lambda c: c["mutation"].update(equivalent_whitelist={}), "equivalent_whitelist"),
    (lambda c: c["mutation"].update(equivalent_whitelist=["x"]), "equivalent_whitelist"),
    (lambda c: c["mutation"].update(equivalent_whitelist=[{"file": "a.py", "line": 1, "op": "RVR", "reason": ""}]), "reason"),
    (lambda c: c["mutation"].update(equivalent_whitelist=[{"file": "a.py", "line": "x", "op": "RVR", "reason": "r"}]), "file"),
    (lambda c: c["mutation"].update(equivalent_whitelist=[{"file": "a.py", "line": 1, "op": "BAD", "reason": "r"}]), "unknown op"),
    (lambda c: c["oracle"].update(mode="bogus"), "oracle.mode"),
    (lambda c: c["oracle"].update(property_tests="x"), "property_tests"),
    (lambda c: c["claim_audit"].update(enabled="yes"), "claim_audit.enabled"),
    (lambda c: c["stub_hunter"].update(enabled=1), "stub_hunter.enabled"),
    (lambda c: c["sign"].update(enabled=0), "sign.enabled"),
    (lambda c: c["sign"].update(key_path=""), "key_path"),
])
def test_validate_config_rejects_invalid(mutate, message: str):
    cfg = default_config()
    cfg["since"] = "HEAD~1"
    cfg["sign"]["enabled"] = True
    cfg["mutation"]["max_mutants"] = 10
    mutate(cfg)
    with pytest.raises(ConfigError) as exc:
        validate_config(cfg)
    assert message in str(exc.value)


def test_validate_config_accepts_partial_and_defaults():
    cfg = validate_config({"schema": "doneproof/config@1"})
    assert cfg["language"] == "python"
    assert cfg["mutation"]["operators"] == ALL_OPERATORS
    assert cfg["oracle"]["mode"] == "none"
    assert cfg["sign"]["enabled"] is True


def test_util_helpers(tmp_path: Path):
    assert normalize_output(f"{tmp_path}\\x in 1.23s\r\n", tmp_path) == "<ROOT>\\x in <TIME>\n"
    assert sha256_text("a") == sha256_text("a")
    assert canonical_json({"b": 1, "a": 2}) == b'{"a":2,"b":1}'
    assert __version__ == "0.1.0"


def test_keypair_recreates_missing_public_without_rotating_private(tmp_path: Path):
    from doneproof.signing import generate_keypair

    priv, pub = generate_keypair(tmp_path, ".doneproof/key.ed25519")
    priv_before, pub_before = priv.read_bytes(), pub.read_bytes()
    pub.unlink()
    priv2, pub2 = generate_keypair(tmp_path, ".doneproof/key.ed25519")
    assert priv2.read_bytes() == priv_before and pub2.read_bytes() == pub_before
