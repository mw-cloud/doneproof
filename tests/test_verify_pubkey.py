from __future__ import annotations

from pathlib import Path

from doneproof.engine import run_check
from doneproof.signing import generate_keypair, key_id_for_public, load_public_key_file
from doneproof.verify import verify_bundle
from tests.conftest import default_config, parse_json, run_cli, write_project

FILES = {
    "logic.py": "def add(a, b):\n    return a + b\n",
    "tests/test_logic.py": "from logic import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
}


def _signed(tmp_path: Path, name: str = "proj", sign: bool = True):
    project = write_project(tmp_path / name, FILES, default_config(sign={"enabled": sign}))
    manifest = run_check(project, since="", quick=False, jobs=1)
    return project, manifest


def test_pinned_pubkey_success_and_embedded_self_attestation(tmp_path: Path) -> None:
    project, manifest = _signed(tmp_path)
    bundle = Path(manifest.bundle_path)
    pub = project / ".doneproof" / "key.ed25519.pub"
    embedded = verify_bundle(bundle, cwd=project)
    assert embedded["status"] == "VERIFIED" and embedded["trust"] == "embedded"
    assert embedded["key_id"] == manifest["signature"]["key_id"]
    pinned = verify_bundle(bundle, cwd=project, trusted_pubkey=pub)
    assert pinned["status"] == "VERIFIED" and pinned["trust"] == "pinned"
    assert pinned["key_id"] == key_id_for_public(load_public_key_file(pub))
    # PEM and hex forms of the same key are accepted.
    raw = load_public_key_file(pub)
    hex_path = tmp_path / "key.hex"
    hex_path.write_text(raw.hex(), encoding="utf-8")
    assert verify_bundle(bundle, cwd=project, replay=False, trusted_pubkey=hex_path)["status"] == "VERIFIED"


def test_pinned_pubkey_rejects_another_signers_bundle(tmp_path: Path) -> None:
    project, manifest = _signed(tmp_path)
    other_root = tmp_path / "other"
    other_root.mkdir()
    _, other_pub = generate_keypair(other_root, "key.ed25519")
    bundle = Path(manifest.bundle_path)
    res = verify_bundle(bundle, cwd=project, trusted_pubkey=other_pub)
    assert res["status"] == "UNTRUSTED_KEY", res
    assert res["signature_verified"] is False and res["trust"] == "pinned_mismatch"
    assert res["key_id"] == manifest["signature"]["key_id"]
    assert res["trusted_key_id"] != res["key_id"]
    assert "pinned public key" in res["reasons"][0]


def test_pinned_pubkey_rejects_unsigned_bundle(tmp_path: Path) -> None:
    project, manifest = _signed(tmp_path, sign=False)
    assert manifest["signature"] is None
    pub = project / ".doneproof" / "key.ed25519.pub"
    # init creates a key even with signing disabled; fall back to a fresh key file if not.
    if not pub.is_file():
        generate_keypair(tmp_path, "fallback.pub")
        pub = tmp_path / "fallback.pub.pub"
    res = verify_bundle(Path(manifest.bundle_path), cwd=project, trusted_pubkey=pub)
    assert res["status"] == "UNTRUSTED_KEY" and res["trust"] == "pinned_missing"
    assert "unsigned" in res["reasons"][0]


def test_cli_verify_pubkey_exit_codes(tmp_path: Path) -> None:
    project, manifest = _signed(tmp_path)
    bundle = Path(manifest.bundle_path)
    pub = project / ".doneproof" / "key.ed25519.pub"
    ok = run_cli(project, "verify", str(bundle), "--pubkey", str(pub))
    assert ok.returncode == 0, ok.stderr
    assert parse_json(ok)["trust"] == "pinned"
    other = tmp_path / "other"
    other.mkdir()
    _, other_pub = generate_keypair(other, "key.ed25519")
    bad = run_cli(project, "verify", str(bundle), "--pubkey", str(other_pub))
    assert bad.returncode == 1 and parse_json(bad)["status"] == "UNTRUSTED_KEY"
    missing = run_cli(project, "verify", str(bundle), "--pubkey", str(tmp_path / "nope.pub"))
    assert missing.returncode == 3
    garbage = tmp_path / "garbage.pub"
    garbage.write_text("not-a-key!", encoding="utf-8")
    assert run_cli(project, "verify", str(bundle), "--pubkey", str(garbage)).returncode == 3
