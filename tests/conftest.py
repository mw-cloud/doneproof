from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from doneproof.cli import AGENT_ENV_MARKERS, AGENT_ENV_PREFIXES
from doneproof.config import DEFAULT_CONFIG, init_project

ROOT = Path(__file__).resolve().parent.parent


def default_config(**overrides: Any) -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["since"] = ""
    cfg["sign"]["enabled"] = False
    cfg["mutation"]["jobs"] = 2
    cfg["mutation"]["timeout_ms"] = 5000
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(cfg.get(key), dict):
            cfg[key].update(value)
        else:
            cfg[key] = value
    return cfg


def write_project(root: Path, files: dict[str, str], config: dict[str, Any] | None = None, init: bool = True) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    if init:
        cfg = config if config is not None else default_config()
        ddir = root / ".doneproof"
        ddir.mkdir(parents=True, exist_ok=True)
        (ddir / "config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8", newline="\n")
        init_project(root)
    return root


def run_cli(root: Path, *args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "doneproof", *args], cwd=str(root), env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )


def parse_json(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    return json.loads(result.stdout)


SIMPLE_APP = '''def add(a, b):
    return a + b
'''
SIMPLE_TEST = '''from logic import add


def test_add():
    assert add(2, 3) == 5
    assert add(-1, 1) == 0
'''


@pytest.fixture
def simple_project(tmp_path: Path) -> Path:
    return write_project(tmp_path / "proj", {"logic.py": SIMPLE_APP, "tests/test_logic.py": SIMPLE_TEST})


@pytest.fixture(scope="session", autouse=True)
def _isolated_baseline_state(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """Keep the user-level baseline trust key out of the real profile during tests."""
    state = tmp_path_factory.mktemp("doneproof-state")
    old = os.environ.get("DONEPROOF_STATE_DIR")
    os.environ["DONEPROOF_STATE_DIR"] = str(state)
    yield state
    if old is None:
        os.environ.pop("DONEPROOF_STATE_DIR", None)
    else:
        os.environ["DONEPROOF_STATE_DIR"] = old


@pytest.fixture(autouse=True)
def _no_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "DONEPROOF_LLM_API_KEY", "DONEPROOF_LLM_BASE_URL", "DONEPROOF_LLM_MODEL",
        "DONEPROOF_APPROVER_KEY", "DONEPROOF_APPROVER_PUBKEY",
        "DONEPROOF_BASELINE_KEY", "DONEPROOF_BASELINE_PUBKEY",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _clean_agent_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests must not depend on whether the host shell is inside an AI agent."""
    for key in list(os.environ):
        upper = key.upper()
        if upper in AGENT_ENV_MARKERS or upper.startswith(AGENT_ENV_PREFIXES):
            monkeypatch.delenv(key, raising=False)
