from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

from .errors import ConfigError
from .util import DEFAULT_MONITOR_GLOBS, LANGUAGES, atomic_write_text

ALL_OPERATORS = ["AOR", "ROR", "COR", "LCR", "UOI", "SDL", "RVR", "CRR"]

DEFAULT_CONFIG: dict[str, Any] = {
    "schema": "doneproof/config@1",
    "language": "python",
    "test_command": "pytest -q",
    "since": "HEAD~1",
    "mutation": {
        "operators": list(ALL_OPERATORS),
        "max_mutants": 80,
        "timeout_ms": 10000,
        "jobs": 4,
        "equivalent_whitelist": [],
        "approver_public_key": None,
    },
    "integrity": {"monitor_globs": list(DEFAULT_MONITOR_GLOBS)},
    "oracle": {
        "mode": "none",
        "reference": None,
        "property_tests": [],
    },
    "claim_audit": {"enabled": True},
    "stub_hunter": {"enabled": True},
    "sign": {"enabled": True, "key_path": ".doneproof/key.ed25519"},
}


def doneproof_dir(root: Path) -> Path:
    return root / ".doneproof"


def config_path(root: Path) -> Path:
    return doneproof_dir(root) / "config.yaml"


def baseline_path(root: Path) -> Path:
    return doneproof_dir(root) / "baseline.json"


def baseline_files_dir(root: Path) -> Path:
    return doneproof_dir(root) / "baseline_files"


def runs_dir(root: Path) -> Path:
    return doneproof_dir(root) / "runs"


def contract_path(root: Path, config: dict[str, Any] | None = None) -> Path:
    name = (config or {}).get("contract_path", "doneproof.contract.yaml")
    return root / name


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _require_bool(value: Any, name: str) -> None:
    if not isinstance(value, bool):
        raise ConfigError(f"{name} must be a boolean")


def validate_config(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigError("config must be a YAML mapping")
    if raw.get("schema") != "doneproof/config@1":
        raise ConfigError("config schema must be 'doneproof/config@1'")
    cfg = _deep_merge(DEFAULT_CONFIG, raw)
    if cfg.get("language") not in LANGUAGES:
        raise ConfigError(f"language must be one of {list(LANGUAGES)} (got {cfg.get('language')!r})")
    if not isinstance(cfg.get("test_command"), str) or not cfg["test_command"].strip():
        raise ConfigError("test_command must be a non-empty string")
    if cfg.get("since") is not None and not isinstance(cfg.get("since"), str):
        raise ConfigError("since must be a string or null")
    if not isinstance(cfg.get("contract_path", "doneproof.contract.yaml"), str):
        raise ConfigError("contract_path must be a string")

    mut = cfg.get("mutation")
    if not isinstance(mut, dict):
        raise ConfigError("mutation must be a mapping")
    ops = mut.get("operators")
    if not isinstance(ops, list) or not ops or any(op not in ALL_OPERATORS for op in ops):
        raise ConfigError(f"mutation.operators must be a non-empty subset of {ALL_OPERATORS}")
    if len(set(ops)) != len(ops):
        raise ConfigError("mutation.operators contains duplicates")
    for key in ("max_mutants", "timeout_ms", "jobs"):
        val = mut.get(key)
        if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
            raise ConfigError(f"mutation.{key} must be a positive integer")
    if not isinstance(mut.get("exclude", []), list) or any(not isinstance(x, str) for x in mut.get("exclude", [])):
        raise ConfigError("mutation.exclude must be a list of directory names")
    wl = mut.get("equivalent_whitelist", [])
    if not isinstance(wl, list):
        raise ConfigError("mutation.equivalent_whitelist must be a list")
    for i, entry in enumerate(wl):
        if not isinstance(entry, dict):
            raise ConfigError(f"mutation.equivalent_whitelist[{i}] must be a mapping with file/line/op/reason")
        if not isinstance(entry.get("reason"), str) or not entry["reason"].strip():
            raise ConfigError(f"mutation.equivalent_whitelist[{i}] must include a non-empty reason")
        if not isinstance(entry.get("file"), str) or not isinstance(entry.get("line"), int):
            raise ConfigError(f"mutation.equivalent_whitelist[{i}] must include file and line")
        if entry.get("op") not in ALL_OPERATORS:
            raise ConfigError(f"mutation.equivalent_whitelist[{i}] has unknown op")
        if "approval" in entry and not isinstance(entry["approval"], str):
            raise ConfigError(f"mutation.equivalent_whitelist[{i}].approval must be a base64 string")
    approver = mut.get("approver_public_key")
    if approver is not None and (not isinstance(approver, str) or not approver.strip()):
        raise ConfigError("mutation.approver_public_key must be null or a non-empty public key string")

    integrity = cfg.get("integrity")
    if not isinstance(integrity, dict):
        raise ConfigError("integrity must be a mapping")
    globs = integrity.get("monitor_globs")
    if not isinstance(globs, list) or any(not isinstance(g, str) or not g.strip() for g in globs):
        raise ConfigError("integrity.monitor_globs must be a list of non-empty glob strings")

    oracle = cfg.get("oracle")
    if not isinstance(oracle, dict):
        raise ConfigError("oracle must be a mapping")
    if oracle.get("mode") not in {"none", "reference", "property"}:
        raise ConfigError("oracle.mode must be one of: none, reference, property")
    if not isinstance(oracle.get("property_tests", []), list) or any(
        not isinstance(x, str) for x in oracle.get("property_tests", [])
    ):
        raise ConfigError("oracle.property_tests must be a list of paths")

    for section in ("claim_audit", "stub_hunter", "sign"):
        sec = cfg.get(section)
        if not isinstance(sec, dict):
            raise ConfigError(f"{section} must be a mapping")
    _require_bool(cfg["claim_audit"].get("enabled"), "claim_audit.enabled")
    _require_bool(cfg["stub_hunter"].get("enabled"), "stub_hunter.enabled")
    _require_bool(cfg["sign"].get("enabled"), "sign.enabled")
    if not isinstance(cfg["sign"].get("key_path"), str) or not cfg["sign"]["key_path"]:
        raise ConfigError("sign.key_path must be a non-empty string")
    return cfg


def load_config(root: Path) -> dict[str, Any]:
    path = config_path(root)
    if not path.exists():
        raise ConfigError(f"not initialized: {path} not found; run 'doneproof init'")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ConfigError(f"cannot parse {path}: {exc}") from exc
    return validate_config(raw)


def init_project(root: Path, lang: str = "python", force: bool = False, approved_by: str | None = None) -> dict[str, Any]:
    if lang not in LANGUAGES:
        raise ConfigError(f"--lang must be one of {list(LANGUAGES)}")
    root = root.resolve()
    if not root.exists():
        raise ConfigError(f"project directory does not exist: {root}")
    ddir = doneproof_dir(root)
    ddir.mkdir(parents=True, exist_ok=True)
    runs_dir(root).mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    skipped: list[str] = []

    cfg_file = config_path(root)
    config_created = force or not cfg_file.exists()
    if config_created:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["language"] = lang
        if lang == "javascript":
            cfg["test_command"] = "npm test"
        header = "# DoneProof configuration. See README.md for every field.\n"
        cfg_file.write_text(header + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
        created.append(str(cfg_file.relative_to(root)))
    else:
        skipped.append(str(cfg_file.relative_to(root)))

    cfg = load_config(root)
    if cfg["sign"]["enabled"]:
        from .signing import generate_keypair

        key_file = root / cfg["sign"]["key_path"]
        pub_file = key_file.with_suffix(key_file.suffix + ".pub")
        had_key, had_pub = key_file.exists(), pub_file.exists()
        if had_key and had_pub:
            skipped.append(cfg["sign"]["key_path"])
        else:
            generate_keypair(root, cfg["sign"]["key_path"])
            if not had_key:
                created.append(cfg["sign"]["key_path"])
            if not had_pub:
                created.append(pub_file.relative_to(root).as_posix())

    from .integrity import snapshot_baseline

    bpath = baseline_path(root)
    if force or config_created or not bpath.exists():
        info = snapshot_baseline(root, approved_by=approved_by or "initial-init")
        created.append(str(bpath.relative_to(root)))
    else:
        skipped.append(str(bpath.relative_to(root)))
    return {"root": str(root), "created": created, "skipped": skipped}
