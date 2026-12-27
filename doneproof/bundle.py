from __future__ import annotations

import copy
import io
import os
import zipfile
from pathlib import Path
from typing import Any

from .signing import sign_manifest
from .util import dump_json, sha256_bytes

FIXED_ZIP_TIME = (2020, 1, 1, 0, 0, 0)


def canonical_zip_bytes(entries: dict[str, bytes]) -> bytes:
    """Deterministic archive encoding so any byte-level bundle edit is detectable."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for name in sorted(entries.keys()):
            info = zipfile.ZipInfo(name, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3
            info.create_version = 20
            info.extract_version = 20
            info.reserved = 0
            info.volume = 0
            info.internal_attr = 0
            info.external_attr = 0o644 << 16
            info.flag_bits = 0
            info.extra = b""
            info.comment = b""
            zf.writestr(info, entries[name], compress_type=zipfile.ZIP_STORED)
    return buf.getvalue()


def build_bundle(
    run_dir: Path,
    manifest_core: dict[str, Any],
    artifacts: dict[str, bytes],
    project_root: Path,
    config: dict[str, Any],
) -> tuple[dict[str, Any], Path]:
    manifest = copy.deepcopy(manifest_core)
    manifest["artifacts"] = {name: sha256_bytes(data) for name, data in sorted(artifacts.items())}
    signature = sign_manifest(manifest, project_root, config)
    manifest["signature"] = signature
    manifest_bytes = (dump_json(manifest) + "\n").encode("utf-8")
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_bytes(manifest_bytes)
    entries = {"manifest.json": manifest_bytes, **artifacts}
    bundle_bytes = canonical_zip_bytes(entries)
    bundle_path = run_dir / "bundle.zip"
    tmp_path = bundle_path.with_name(bundle_path.name + f".tmp-{os.getpid()}")
    tmp_path.write_bytes(bundle_bytes)
    os.replace(tmp_path, bundle_path)
    return manifest, bundle_path
