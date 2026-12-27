from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
import yaml

from conftest import default_config, write_project
from doneproof.bundle import canonical_zip_bytes
from doneproof.engine import run_check
from doneproof.verify import verify_bundle

CONTRACT = {
    "schema": "doneproof/contract@1", "id": "bundle-test",
    "criteria": [{"id": "C1", "kind": "example", "statement": "adds", "test_ref": "tests/test_logic.py::test_add"}],
}


def _make(tmp_path: Path, signed: bool = True, with_contract: bool = False, name: str = "p"):
    cfg = default_config(
        test_command="pytest -q tests",
        mutation={"operators": ["AOR", "RVR"], "jobs": 1},
        sign={"enabled": signed},
    )
    files = {
        "logic.py": "def add(a, b):\n    return a + b\n",
        "tests/test_logic.py": "from logic import add\n\ndef test_add():\n    assert add(2, 3) == 5\n    assert add(-1, 1) == 0\n",
    }
    if with_contract:
        files["doneproof.contract.yaml"] = yaml.safe_dump(CONTRACT)
    root = write_project(tmp_path / name, files, cfg)
    return root, run_check(root, since="", jobs=1)


def _rewrite_bundle(path: Path, entries: dict[str, bytes]) -> None:
    path.write_bytes(canonical_zip_bytes(entries))


def _entries(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def test_valid_signed_bundle_verifies_and_replays(tmp_path: Path):
    root, manifest = _make(tmp_path, signed=True, with_contract=True)
    bundle = Path(manifest.bundle_path)
    assert bundle.is_file()
    assert manifest["signature"]["alg"] == "ed25519"
    assert manifest["artifacts"]["artifacts/test.stdout.txt"].startswith("sha256:")
    res = verify_bundle(bundle, cwd=root)
    assert res["status"] == "VERIFIED" and res["signature_verified"] is True
    assert res["artifact_count"] >= 4
    assert res["replayed_commands"] and res["replayed_commands"][0]["ok"] is True
    assert res["reasons"] == []


def test_unsigned_bundle_is_explicitly_verified_unsigned(tmp_path: Path):
    root, manifest = _make(tmp_path, signed=False)
    assert manifest["signature"] is None
    res = verify_bundle(Path(manifest.bundle_path), cwd=root)
    assert res["status"] == "VERIFIED_UNSIGNED" and res["signature_verified"] is False
    assert "no signature" in res["reasons"][0]


def test_flipping_any_single_byte_is_tampered(tmp_path: Path):
    root, manifest = _make(tmp_path)
    bundle = Path(manifest.bundle_path)
    data = bundle.read_bytes()
    offsets = sorted({0, 1, 2, 4, len(data) // 4, len(data) // 2, len(data) - 3, len(data) - 2, len(data) - 1})
    for off in offsets:
        tampered = bytearray(data)
        tampered[off] ^= 0x01
        path = root / f"tampered_{off}.zip"
        path.write_bytes(bytes(tampered))
        res = verify_bundle(path, cwd=root, replay=False)
        assert res["status"] == "TAMPERED_BUNDLE", (off, res)
        assert res["reasons"]


def test_modified_manifest_fails_signature(tmp_path: Path):
    root, manifest = _make(tmp_path)
    bundle = Path(manifest.bundle_path)
    entries = _entries(bundle)
    m = json.loads(entries["manifest.json"])
    m["verdict"] = "PASS"
    m["tests"]["passed"] = 999
    entries["manifest.json"] = (json.dumps(m, indent=2) + "\n").encode("utf-8")
    _rewrite_bundle(bundle, entries)
    res = verify_bundle(bundle, cwd=root, replay=False)
    assert res["status"] == "TAMPERED_BUNDLE" and "signature" in res["reasons"][0]


def test_modified_artifact_with_rehashed_manifest_fails_signature(tmp_path: Path):
    root, manifest = _make(tmp_path)
    bundle = Path(manifest.bundle_path)
    entries = _entries(bundle)
    m = json.loads(entries["manifest.json"])
    name = "artifacts/test.stdout.txt"
    entries[name] = b"forged output\n"
    import hashlib

    m["artifacts"][name] = "sha256:" + hashlib.sha256(entries[name]).hexdigest()
    entries["manifest.json"] = (json.dumps(m, indent=2) + "\n").encode("utf-8")
    _rewrite_bundle(bundle, entries)
    res = verify_bundle(bundle, cwd=root, replay=False)
    assert res["status"] == "TAMPERED_BUNDLE" and "signature" in res["reasons"][0]


def test_extra_and_missing_artifacts_and_bad_archives(tmp_path: Path):
    root, manifest = _make(tmp_path)
    bundle = Path(manifest.bundle_path)
    original = _entries(bundle)
    extra = dict(original)
    extra["artifacts/extra.txt"] = b"extra"
    _rewrite_bundle(bundle, extra)
    assert verify_bundle(bundle, cwd=root, replay=False)["status"] == "TAMPERED_BUNDLE"
    missing = dict(original)
    missing.pop("artifacts/test.stderr.txt")
    _rewrite_bundle(bundle, missing)
    res = verify_bundle(bundle, cwd=root, replay=False)
    assert res["status"] == "TAMPERED_BUNDLE" and "missing" in res["reasons"][0]
    (root / "junk.zip").write_bytes(b"not a zip")
    assert verify_bundle(root / "junk.zip", cwd=root)["status"] == "TAMPERED_BUNDLE"
    assert verify_bundle(root / "missing.zip", cwd=root)["status"] == "TAMPERED_BUNDLE"


def test_duplicate_zip_entries_rejected(tmp_path: Path):
    root, manifest = _make(tmp_path)
    bundle = Path(manifest.bundle_path)
    entries = _entries(bundle)
    path = root / "dup.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        from doneproof.bundle import FIXED_ZIP_TIME

        for name, data in entries.items():
            info = zipfile.ZipInfo(name, date_time=FIXED_ZIP_TIME)
            zf.writestr(info, data)
        info = zipfile.ZipInfo("manifest.json", date_time=FIXED_ZIP_TIME)
        zf.writestr(info, entries["manifest.json"])
    res = verify_bundle(path, cwd=root, replay=False)
    assert res["status"] == "TAMPERED_BUNDLE" and "duplicate" in res["reasons"][0]


def test_missing_manifest_and_bad_json(tmp_path: Path):
    root, manifest = _make(tmp_path)
    bundle = Path(manifest.bundle_path)
    entries = _entries(bundle)
    entries.pop("manifest.json")
    _rewrite_bundle(bundle, entries)
    assert "manifest.json missing" in verify_bundle(bundle, cwd=root, replay=False)["reasons"][0]
    _rewrite_bundle(bundle, {"manifest.json": b"{not json"})
    res = verify_bundle(bundle, cwd=root, replay=False)
    assert res["status"] == "TAMPERED_BUNDLE" and "JSON" in res["reasons"][0]
    _rewrite_bundle(bundle, {"manifest.json": b'{"schema":"wrong"}'})
    assert verify_bundle(bundle, cwd=root, replay=False)["status"] == "TAMPERED_BUNDLE"


def test_replay_mismatch_on_code_or_contract_change(tmp_path: Path):
    root, manifest = _make(tmp_path, with_contract=True)
    bundle = Path(manifest.bundle_path)
    contract_path = root / "doneproof.contract.yaml"
    original_contract = contract_path.read_text(encoding="utf-8")
    contract_path.write_text(original_contract.replace("adds", "changed"), encoding="utf-8")
    res = verify_bundle(bundle, cwd=root)
    assert res["status"] == "MISMATCH" and any("contract hash differs" in r for r in res["reasons"])
    contract_path.write_text(original_contract, encoding="utf-8")
    (root / "logic.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    res2 = verify_bundle(bundle, cwd=root)
    assert res2["status"] == "MISMATCH"
    assert res2["replayed_commands"][0]["ok"] is False
    assert any("exit differs" in r or "hash differs" in r for r in res2["reasons"])


def test_replay_missing_contract_file(tmp_path: Path):
    root, manifest = _make(tmp_path, with_contract=True)
    (root / "doneproof.contract.yaml").unlink()
    res = verify_bundle(Path(manifest.bundle_path), cwd=root)
    assert res["status"] == "MISMATCH" and any("missing" in r for r in res["reasons"])


def test_verify_payload_hash_and_signature_edge_cases(tmp_path: Path):
    from doneproof.signing import verify_signature

    root, manifest = _make(tmp_path)
    ok, detail = verify_signature(manifest)
    assert ok and detail == "verified"
    no_sig = {k: v for k, v in manifest.items() if k != "signature"}
    assert verify_signature(no_sig) == (False, "unsigned")
    bad_alg = {**manifest, "signature": {**manifest["signature"], "alg": "rsa"}}
    assert verify_signature(bad_alg)[0] is False
    bad_payload = {**manifest, "verdict": "FAIL"}
    assert verify_signature(bad_payload)[0] is False
    wrong_hash = {**manifest, "signature": {**manifest["signature"], "payload_sha256": "sha256:00"}}
    bad_key = {**manifest, "signature": {**manifest["signature"], "key_id": "other"}}
    assert verify_signature(wrong_hash)[0] is False or verify_signature(bad_key)[0] is False
