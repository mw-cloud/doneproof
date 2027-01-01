from __future__ import annotations

import json
import tempfile
import zipfile
import zlib
from pathlib import Path
from typing import Any

import yaml

from .runner import build_test_argv, execute_argv, project_uses_hypothesis, wrap_with_coverage
from .signing import key_id_for_public, load_public_key_file, verify_signature
from .util import build_env, normalize_output, sha256_bytes, sha256_file, sha256_text


def _tampered(bundle_path: Path, reasons: list[str], verified_sig: bool = False) -> dict[str, Any]:
    return {
        "schema": "doneproof/verify@1",
        "status": "TAMPERED_BUNDLE",
        "bundle": str(bundle_path),
        "signature_verified": verified_sig,
        "artifact_count": 0,
        "replayed_commands": [],
        "reasons": reasons,
    }


def verify_bundle(
    bundle_path: Path, cwd: Path | None = None, replay: bool = True,
    trusted_pubkey: Path | str | None = None,
) -> dict[str, Any]:
    """Verify bundle bytes, signature, artifacts and replay.

    Without trusted_pubkey the Ed25519 key embedded in the manifest is used, which
    proves integrity only (self-attestation). Pass trusted_pubkey to pin the signer.
    """
    bundle_path = bundle_path.resolve()
    cwd = (cwd or Path.cwd()).resolve()
    pinned_raw = load_public_key_file(Path(trusted_pubkey)) if trusted_pubkey is not None else None
    if not bundle_path.is_file():
        return _tampered(bundle_path, [f"bundle not found: {bundle_path}"])
    try:
        actual_bundle_bytes = bundle_path.read_bytes()
        with zipfile.ZipFile(bundle_path, "r") as zf:
            infos = zf.infolist()
            names = [i.filename for i in infos]
            if len(names) != len(set(names)):
                return _tampered(bundle_path, ["duplicate entries in bundle"])
            if "manifest.json" not in names:
                return _tampered(bundle_path, ["manifest.json missing from bundle"])
            raw: dict[str, bytes] = {}
            for info in infos:
                raw[info.filename] = zf.read(info)
    except (zipfile.BadZipFile, zlib.error, RuntimeError, OSError, EOFError, ValueError) as exc:
        return _tampered(bundle_path, [f"bundle archive is corrupt: {exc}"])

    from .bundle import canonical_zip_bytes

    if canonical_zip_bytes(raw) != actual_bundle_bytes:
        return _tampered(bundle_path, ["bundle bytes differ from canonical archive encoding (metadata/comment/trailing/tampered content)"])

    try:
        manifest = json.loads(raw["manifest.json"].decode("utf-8"))
    except Exception as exc:
        return _tampered(bundle_path, [f"manifest.json is not valid UTF-8 JSON: {exc}"])
    if not isinstance(manifest, dict) or manifest.get("schema") != "doneproof/evidence@1":
        return _tampered(bundle_path, ["manifest schema is not doneproof/evidence@1"])

    def _with_manifest(result: dict[str, Any]) -> dict[str, Any]:
        verdict = manifest.get("verdict")
        quick = bool(manifest.get("quick"))
        result["verdict"] = verdict
        result["quick"] = quick
        result["completion_verified"] = bool(
            result.get("status") in {"VERIFIED", "VERIFIED_UNSIGNED"}
            and verdict == "PASS" and not quick
        )
        return result

    sig_info = manifest.get("signature")
    unsigned = not sig_info
    key_id: str | None = None
    trust = "unsigned"
    if pinned_raw is not None and unsigned:
        return _with_manifest({
            "schema": "doneproof/verify@1",
            "status": "UNTRUSTED_KEY",
            "bundle": str(bundle_path),
            "signature_verified": False,
            "key_id": None,
            "trusted_key_id": key_id_for_public(pinned_raw),
            "trust": "pinned_missing",
            "artifact_count": 0,
            "replayed_commands": [],
            "reasons": ["bundle is unsigned, but a trusted public key was pinned"],
        })
    if not unsigned:
        ok, detail = verify_signature(manifest)
        if not ok:
            return _tampered(bundle_path, [f"signature verification failed: {detail}"], verified_sig=False)
        key_id = sig_info.get("key_id") if isinstance(sig_info, dict) else None
        if pinned_raw is not None:
            from .util import base64_decode

            try:
                embedded_raw = base64_decode(sig_info["pubkey"])
            except Exception:
                embedded_raw = b""
            if embedded_raw != pinned_raw:
                return _with_manifest({
                    "schema": "doneproof/verify@1",
                    "status": "UNTRUSTED_KEY",
                    "bundle": str(bundle_path),
                    "signature_verified": False,
                    "key_id": key_id,
                    "trusted_key_id": key_id_for_public(pinned_raw),
                    "trust": "pinned_mismatch",
                    "artifact_count": 0,
                    "replayed_commands": [],
                    "reasons": [
                        f"bundle is signed by {key_id}, but the pinned public key is {key_id_for_public(pinned_raw)}"
                    ],
                })
            trust = "pinned"
        else:
            trust = "embedded"

    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        return _tampered(bundle_path, ["manifest.artifacts is missing or invalid"], verified_sig=not unsigned)
    listed = set(artifacts.keys())
    present = set(raw.keys()) - {"manifest.json"}
    if listed != present:
        missing = sorted(listed - present)
        extra = sorted(present - listed)
        reasons = []
        if missing:
            reasons.append(f"artifact missing from bundle: {', '.join(missing[:5])}")
        if extra:
            reasons.append(f"unlisted file in bundle: {', '.join(extra[:5])}")
        return _tampered(bundle_path, reasons, verified_sig=not unsigned)
    for name, expected in artifacts.items():
        actual = sha256_bytes(raw[name])
        if actual != expected:
            return _tampered(bundle_path, [f"artifact hash mismatch: {name}"], verified_sig=not unsigned)

    replayed: list[dict[str, Any]] = []
    mismatch_reasons: list[str] = []
    if replay:
        integrity_info = manifest.get("integrity")
        if not isinstance(integrity_info, dict) or not isinstance(integrity_info.get("baseline_hash"), str):
            mismatch_reasons.append("manifest has no integrity binding for monitored test assets")
        else:
            from .config import baseline_path
            from .integrity import check_integrity

            expected_baseline = integrity_info["baseline_hash"]
            current_baseline = baseline_path(cwd)
            try:
                if not current_baseline.is_file():
                    mismatch_reasons.append("baseline missing in checkout: .doneproof/baseline.json")
                elif sha256_file(current_baseline) != expected_baseline:
                    mismatch_reasons.append("baseline hash differs from evidence: .doneproof/baseline.json")
                else:
                    current_integrity = check_integrity(cwd)
                    if current_integrity["baseline_hash"] != expected_baseline:
                        mismatch_reasons.append("baseline hash differs from evidence: .doneproof/baseline.json")
                    if current_integrity["tamper"]:
                        mismatch_reasons.append(
                            "monitored test/config files differ from evidence: "
                            + "; ".join(current_integrity["tamper"][:5])
                        )
            except Exception as exc:
                mismatch_reasons.append(f"cannot verify monitored test assets: {exc}")
        contract = manifest.get("contract") or {}
        expected_contract_hash = contract.get("hash") if isinstance(contract, dict) else None
        if expected_contract_hash:
            contract_rel = contract.get("path") or "doneproof.contract.yaml"
            contract_file = cwd / contract_rel
            if not contract_file.is_file():
                mismatch_reasons.append(f"contract missing in checkout: {contract_rel}")
            elif sha256_file(contract_file) != expected_contract_hash:
                mismatch_reasons.append(f"contract hash differs from evidence: {contract_rel}")
        commands = manifest.get("commands") or []
        bundled_config: dict[str, Any] | None = None
        if "artifacts/config.yaml" in raw:
            try:
                loaded = yaml.safe_load(raw["artifacts/config.yaml"].decode("utf-8"))
                bundled_config = loaded if isinstance(loaded, dict) else None
            except Exception:
                bundled_config = None
        disable_hypothesis = not project_uses_hypothesis(cwd, bundled_config)
        with tempfile.TemporaryDirectory(prefix="doneproof-verify-") as tmp:
            tmp_dir = Path(tmp)
            for idx, command in enumerate(commands):
                if not isinstance(command, dict) or command.get("replay") is False:
                    continue
                cmd_text = command.get("cmd")
                if not isinstance(cmd_text, str) or not cmd_text.strip():
                    mismatch_reasons.append(f"command[{idx}] has no cmd to replay")
                    continue
                report_path = tmp_dir / f"pytest_report_{idx}.json"
                language = (bundled_config or {}).get("language") or "python"
                argv = build_test_argv(
                    cmd_text, report_path, root=cwd, disable_hypothesis=disable_hypothesis,
                    language=language,
                )
                coverage_data = tmp_dir / f".coverage.{idx}"
                if command.get("coverage"):
                    wrapped = wrap_with_coverage(argv, coverage_data)
                    if wrapped is None:
                        mismatch_reasons.append(f"command[{idx}] was recorded with coverage but cannot be replayed")
                        continue
                    argv = wrapped
                env = build_env(cwd, offline=bool(command.get("offline")))
                if command.get("coverage"):
                    env["COVERAGE_FILE"] = str(coverage_data)
                timeout_ms = max(180000, int(command.get("duration_ms") or 0) * 20)
                try:
                    res = execute_argv(argv, cwd, report_path, timeout_ms=timeout_ms, env=env)
                except Exception as exc:
                    mismatch_reasons.append(f"command[{idx}] replay failed to start: {exc}")
                    replayed.append({"index": idx, "cmd": cmd_text, "ok": False, "reason": str(exc)})
                    continue
                actual_hash = sha256_text(normalize_output(res["stdout"], cwd))
                ok = (not res["timed_out"]) and res["exit_code"] == command.get("exit") and actual_hash == command.get("stdout_hash")
                entry = {
                    "index": idx, "cmd": cmd_text, "ok": ok,
                    "expected_exit": command.get("exit"), "actual_exit": res["exit_code"],
                    "expected_stdout_hash": command.get("stdout_hash"), "actual_stdout_hash": actual_hash,
                }
                replayed.append(entry)
                if not ok:
                    if res["timed_out"]:
                        mismatch_reasons.append(f"command[{idx}] timed out during replay")
                    elif res["exit_code"] != command.get("exit"):
                        mismatch_reasons.append(f"command[{idx}] exit differs: expected {command.get('exit')}, got {res['exit_code']}")
                    else:
                        mismatch_reasons.append(f"command[{idx}] normalized stdout hash differs: expected {command.get('stdout_hash')}, got {actual_hash}")

    if mismatch_reasons:
        return _with_manifest({
            "schema": "doneproof/verify@1",
            "status": "MISMATCH",
            "bundle": str(bundle_path),
            "signature_verified": not unsigned,
            "artifact_count": len(artifacts),
            "replayed_commands": replayed,
            "key_id": key_id,
            "trust": trust,
            "reasons": mismatch_reasons,
        })
    return _with_manifest({
        "schema": "doneproof/verify@1",
        "status": "VERIFIED_UNSIGNED" if unsigned else "VERIFIED",
        "bundle": str(bundle_path),
        "signature_verified": not unsigned,
        "artifact_count": len(artifacts),
        "replayed_commands": replayed,
        "key_id": key_id,
        "trust": trust,
        "reasons": [] if not unsigned else ["bundle has no signature; artifact hashes and replay still verified"],
    })
