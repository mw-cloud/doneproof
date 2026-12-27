from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .util import atomic_write_text, base64_decode, base64_encode, canonical_json, sha256_bytes

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )
    from cryptography.hazmat.primitives import serialization
except Exception:  # pragma: no cover - dependency is declared, error is explicit
    Ed25519PrivateKey = None  # type: ignore[assignment]
    Ed25519PublicKey = None  # type: ignore[assignment]


def _require_crypto() -> None:
    if Ed25519PrivateKey is None:
        raise ConfigError("cryptography is required for Ed25519 signing; install cryptography or set sign.enabled: false")


def key_id_for_public(public_raw: bytes) -> str:
    return "local-" + sha256_bytes(public_raw).split(":", 1)[1][:16]


def generate_keypair(project_root: Path, key_path: str) -> tuple[Path, Path]:
    _require_crypto()
    private_path = project_root / key_path
    public_path = private_path.with_suffix(private_path.suffix + ".pub")
    if private_path.exists():
        if not public_path.exists():
            try:
                priv_raw = base64_decode(private_path.read_text(encoding="utf-8").strip())
                priv = Ed25519PrivateKey.from_private_bytes(priv_raw)
            except Exception as exc:
                raise ConfigError(f"cannot load signing key {key_path}: {exc}") from exc
            pub_raw = priv.public_key().public_bytes(
                encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
            )
            atomic_write_text(public_path, base64_encode(pub_raw) + "\n")
        return private_path, public_path
    priv = Ed25519PrivateKey.generate()
    priv_raw = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_raw = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )
    atomic_write_text(private_path, base64_encode(priv_raw) + "\n")
    atomic_write_text(public_path, base64_encode(pub_raw) + "\n")
    return private_path, public_path


def sign_manifest(manifest_without_signature: dict[str, Any], project_root: Path, config: dict[str, Any]) -> dict[str, Any] | None:
    sign_cfg = config.get("sign", {})
    if not sign_cfg.get("enabled", True):
        return None
    _require_crypto()
    key_path = sign_cfg.get("key_path", ".doneproof/key.ed25519")
    private_path, public_path = generate_keypair(project_root, key_path)
    try:
        priv_raw = base64_decode(private_path.read_text(encoding="utf-8").strip())
        pub_raw = base64_decode(public_path.read_text(encoding="utf-8").strip())
        priv = Ed25519PrivateKey.from_private_bytes(priv_raw)
    except Exception as exc:
        raise ConfigError(f"cannot load signing key {key_path}: {exc}") from exc
    from .util import canonical_json

    payload = canonical_json(manifest_without_signature)
    sig = priv.sign(payload)
    return {
        "alg": "ed25519",
        "key_id": key_id_for_public(pub_raw),
        "pubkey": base64_encode(pub_raw),
        "sig": base64_encode(sig),
        "payload_sha256": sha256_bytes(payload),
    }


def verify_signature(manifest: dict[str, Any]) -> tuple[bool, str]:
    sig_info = manifest.get("signature")
    if not sig_info:
        return False, "unsigned"
    _require_crypto()
    try:
        if sig_info.get("alg") != "ed25519":
            return False, "unsupported signature algorithm"
        pub_raw = base64_decode(sig_info["pubkey"])
        sig = base64_decode(sig_info["sig"])
        pub = Ed25519PublicKey.from_public_bytes(pub_raw)
        unsigned_manifest = {k: v for k, v in manifest.items() if k != "signature"}
        from .util import canonical_json

        payload = canonical_json(unsigned_manifest)
        pub.verify(sig, payload)
        if sig_info.get("payload_sha256") and sig_info["payload_sha256"] != sha256_bytes(payload):
            return False, "payload hash mismatch"
        if sig_info.get("key_id") != key_id_for_public(pub_raw):
            return False, "key id mismatch"
        return True, "verified"
    except Exception as exc:
        return False, f"signature verification failed: {exc}"


def parse_public_key_text(text: str, source: str = "public key") -> bytes:
    """Parse a pinned Ed25519 public key from base64 raw, PEM, or 64-char hex."""
    text = text.strip()
    if not text:
        raise ConfigError(f"{source} is empty")
    try:
        if "BEGIN PUBLIC KEY" in text:
            key = serialization.load_pem_public_key(text.encode("utf-8"))
            if not isinstance(key, Ed25519PublicKey):
                raise ValueError("not an Ed25519 public key")
            raw = key.public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
        elif len(text) == 64 and all(c in "0123456789abcdefABCDEF" for c in text):
            raw = bytes.fromhex(text)
        else:
            raw = base64_decode(text.splitlines()[0].strip())
    except Exception as exc:
        raise ConfigError(f"cannot parse {source}: {exc}") from exc
    if len(raw) != 32:
        raise ConfigError(f"{source} must decode to 32 Ed25519 bytes")
    return raw


def load_public_key_file(path: Path) -> bytes:
    """Load a pinned Ed25519 public key from base64 raw, PEM, or 64-char hex."""
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ConfigError(f"cannot read trusted public key {path}: {exc}") from exc
    return parse_public_key_text(text, f"trusted public key {path}")


def load_private_key_file(path: Path) -> Ed25519PrivateKey:
    _require_crypto()
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ConfigError(f"cannot read private key {path}: {exc}") from exc
    try:
        if "BEGIN PRIVATE KEY" in text:
            key = serialization.load_pem_private_key(text.encode("utf-8"), password=None)
            if not isinstance(key, Ed25519PrivateKey):
                raise ValueError("not an Ed25519 private key")
            return key
        return Ed25519PrivateKey.from_private_bytes(base64_decode(text.splitlines()[0].strip()))
    except Exception as exc:
        raise ConfigError(f"cannot parse private key {path}: {exc}") from exc


def whitelist_payload(entry: dict[str, Any]) -> bytes:
    return canonical_json({
        "schema": "doneproof/whitelist-approval@1",
        "file": str(entry.get("file", "")).replace("\\", "/"),
        "line": int(entry.get("line", 0)),
        "op": str(entry.get("op", "")),
        "reason": str(entry.get("reason", "")),
    })


def sign_whitelist_entry(entry: dict[str, Any], private_key_path: Path | str) -> str:
    """Return the base64 approval token for one equivalent_whitelist entry."""
    key = load_private_key_file(Path(private_key_path))
    return base64_encode(key.sign(whitelist_payload(entry)))


def whitelist_approver_keys(config: dict[str, Any]) -> list[bytes]:
    import os

    keys: list[bytes] = []
    raw_cfg = (config.get("mutation") or {}).get("approver_public_key")
    if isinstance(raw_cfg, str) and raw_cfg.strip():
        try:
            keys.append(parse_public_key_text(raw_cfg, "mutation.approver_public_key"))
        except ConfigError:
            pass
    env_value = os.environ.get("DONEPROOF_APPROVER_PUBKEY", "").strip()
    if env_value:
        try:
            if Path(env_value).is_file():
                keys.append(load_public_key_file(Path(env_value)))
            else:
                keys.append(parse_public_key_text(env_value, "DONEPROOF_APPROVER_PUBKEY"))
        except ConfigError:
            pass
    return keys


def verify_whitelist_approval(entry: dict[str, Any], approver_keys: list[bytes]) -> bool:
    token = entry.get("approval")
    if not isinstance(token, str) or not token.strip() or not approver_keys:
        return False
    _require_crypto()
    try:
        sig = base64_decode(token.strip())
        payload = whitelist_payload(entry)
    except Exception:
        return False
    for raw in approver_keys:
        try:
            Ed25519PublicKey.from_public_bytes(raw).verify(sig, payload)
            return True
        except Exception:
            continue
    return False


def public_key_b64_from_private(private_key_path: Path | str) -> str:
    key = load_private_key_file(Path(private_key_path))
    raw = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )
    return base64_encode(raw)


def baseline_signing_payload(data: dict[str, Any]) -> bytes:
    return canonical_json({k: v for k, v in data.items() if k != "signature"})


def baseline_trust_keys() -> list[bytes]:
    """Optional external trust anchor for baseline signatures: DONEPROOF_BASELINE_PUBKEY."""
    import os

    value = os.environ.get("DONEPROOF_BASELINE_PUBKEY", "").strip()
    if not value:
        return []
    path = Path(value)
    if path.is_file():
        return [load_public_key_file(path)]
    return [parse_public_key_text(value, "DONEPROOF_BASELINE_PUBKEY")]


def baseline_state_dir() -> Path:
    """User-level state directory for baseline trust, outside any project checkout."""
    override = os.environ.get("DONEPROOF_STATE_DIR", "").strip()
    if override:
        return Path(override)
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "doneproof"
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg) / "doneproof"


def default_baseline_key_path() -> Path:
    return baseline_state_dir() / "baseline_key.ed25519"


def _public_raw_from_private(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )


def _default_baseline_public_key() -> bytes | None:
    key_path = default_baseline_key_path()
    pub_path = key_path.with_suffix(key_path.suffix + ".pub")
    if pub_path.is_file():
        return load_public_key_file(pub_path)
    if key_path.is_file():
        return _public_raw_from_private(load_private_key_file(key_path))
    return None


def _default_baseline_signing_key() -> Ed25519PrivateKey:
    _require_crypto()
    key_path = default_baseline_key_path()
    try:
        generate_keypair(key_path.parent, key_path.name)
    except OSError as exc:
        raise ConfigError(f"cannot create default baseline key under {key_path.parent}: {exc}") from exc
    key = load_private_key_file(key_path)
    pub_path = key_path.with_suffix(key_path.suffix + ".pub")
    expected = load_public_key_file(pub_path)
    if _public_raw_from_private(key) != expected:
        raise ConfigError(
            f"default baseline key pair mismatch under {key_path.parent}; a human must repair or remove it"
        )
    if os.name != "nt":
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
    return key


def _baseline_signing_key(project_root: Path, config: dict[str, Any] | None) -> Ed25519PrivateKey:
    _require_crypto()
    env_key = os.environ.get("DONEPROOF_BASELINE_KEY", "").strip()
    if env_key:
        path = Path(env_key)
        if not path.is_file():
            raise ConfigError(f"DONEPROOF_BASELINE_KEY does not point to a private key file: {env_key}")
        return load_private_key_file(path)
    # Never reuse the project-local manifest key: a default baseline signature must come
    # from a key stored outside the repository checkout.
    return _default_baseline_signing_key()


def expected_baseline_public_keys() -> list[bytes]:
    """Trusted baseline signer keys: explicit pin/env key, else the user-level default key."""
    pinned = baseline_trust_keys()
    if pinned:
        return pinned
    env_key = os.environ.get("DONEPROOF_BASELINE_KEY", "").strip()
    if env_key:
        path = Path(env_key)
        if not path.is_file():
            raise ConfigError(f"DONEPROOF_BASELINE_KEY does not point to a private key file: {env_key}")
        return [_public_raw_from_private(load_private_key_file(path))]
    pub = _default_baseline_public_key()
    return [pub] if pub is not None else []


def sign_baseline_data(data: dict[str, Any], project_root: Path, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Attach an Ed25519 signature over the canonical baseline payload.

    If DONEPROOF_BASELINE_PUBKEY is set, refuse to write a baseline signed by any other key.
    """
    key = _baseline_signing_key(Path(project_root).resolve(), config)
    pub_raw = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
    )
    pinned = baseline_trust_keys()
    if pinned and not any(pub_raw == raw for raw in pinned):
        raise ConfigError(
            "DONEPROOF_BASELINE_PUBKEY is pinned to a different key; set DONEPROOF_BASELINE_KEY "
            "to the matching private key before updating the baseline"
        )
    payload = baseline_signing_payload(data)
    sig = key.sign(payload)
    data["signature"] = {
        "alg": "ed25519",
        "pubkey": base64_encode(pub_raw),
        "sig": base64_encode(sig),
        "payload_sha256": sha256_bytes(payload),
    }
    return data


def verify_baseline_signature(data: dict[str, Any]) -> tuple[bool, str]:
    _require_crypto()
    sig_info = data.get("signature")
    if not isinstance(sig_info, dict):
        return False, "baseline is not signed"
    if sig_info.get("alg") != "ed25519":
        return False, "unsupported baseline signature algorithm"
    try:
        pub_raw = base64_decode(sig_info["pubkey"])
        sig = base64_decode(sig_info["sig"])
        pub = Ed25519PublicKey.from_public_bytes(pub_raw)
        payload = baseline_signing_payload(data)
        pub.verify(sig, payload)
    except Exception as exc:
        return False, f"baseline signature verification failed: {exc}"
    if sig_info.get("payload_sha256") and sig_info["payload_sha256"] != sha256_bytes(payload):
        return False, "baseline payload hash mismatch"
    pinned = baseline_trust_keys()
    if pinned:
        if not any(pub_raw == raw for raw in pinned):
            return False, "baseline signer does not match pinned DONEPROOF_BASELINE_PUBKEY"
        return True, "verified"
    expected = expected_baseline_public_keys()
    if not expected:
        return False, (
            "default baseline signing key not found; a human must run "
            "'doneproof baseline update --approved-by <name>' to re-establish baseline trust"
        )
    if not any(pub_raw == raw for raw in expected):
        return False, (
            "baseline signer does not match the trusted baseline key "
            f"({default_baseline_key_path()}); a human must re-trust with "
            "'doneproof baseline update --approved-by <name>'"
        )
    return True, "verified"
