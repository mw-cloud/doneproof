"""Subprocess worker for reference oracle comparisons."""
from __future__ import annotations

import json
import sys
from pathlib import Path

_PACKAGE_ROOT = str(Path(__file__).resolve().parent.parent)
if _PACKAGE_ROOT not in sys.path:
    sys.path.insert(0, _PACKAGE_ROOT)


def main() -> int:
    from doneproof.errors import ConfigError
    from doneproof.oracle import _run_reference_oracle_impl

    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out_path = Path(sys.argv[2])
    try:
        result = _run_reference_oracle_impl(Path(request["root"]), request["oracle"])
        payload = {"ok": True, "result": result}
    except ConfigError as exc:
        payload = {"ok": False, "kind": "config", "error": str(exc)}
    except Exception as exc:
        payload = {"ok": False, "kind": "error", "error": f"{type(exc).__name__}: {exc}"}
    out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
