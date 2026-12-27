from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

import yaml

from .config import contract_path
from .errors import ConfigError
from .util import build_env, dump_json, python_argv, sha256_file, split_command

CONTRACT_SCHEMA = "doneproof/contract@1"
CRITERION_KINDS = {"example", "property", "invariant", "forbidden", "regression"}


def validate_contract_data(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigError("contract must be a YAML mapping")
    if raw.get("schema") != CONTRACT_SCHEMA:
        raise ConfigError(f"contract schema must be '{CONTRACT_SCHEMA}'")
    if not isinstance(raw.get("id"), str) or not raw["id"].strip():
        raise ConfigError("contract.id must be a non-empty string")
    criteria = raw.get("criteria")
    if not isinstance(criteria, list) or not criteria:
        raise ConfigError("contract.criteria must be a non-empty list")
    seen: set[str] = set()
    clean: list[dict[str, Any]] = []
    for i, item in enumerate(criteria):
        if not isinstance(item, dict):
            raise ConfigError(f"contract.criteria[{i}] must be a mapping")
        cid = item.get("id")
        if not isinstance(cid, str) or not cid.strip():
            raise ConfigError(f"contract.criteria[{i}].id must be a non-empty string")
        if cid in seen:
            raise ConfigError(f"duplicate criterion id: {cid}")
        seen.add(cid)
        kind = item.get("kind", "example")
        if kind not in CRITERION_KINDS:
            raise ConfigError(f"criterion {cid}: kind must be one of {sorted(CRITERION_KINDS)}")
        statement = item.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            raise ConfigError(f"criterion {cid}: statement must be a non-empty string")
        test_ref = item.get("test_ref")
        if test_ref is None:
            test_ref = ""
        if not isinstance(test_ref, str):
            raise ConfigError(f"criterion {cid}: test_ref must be a string")
        clean.append({"id": cid, "kind": kind, "statement": statement.strip(), "test_ref": test_ref.strip()})
    out = {"schema": CONTRACT_SCHEMA, "id": raw["id"], "criteria": clean}
    if isinstance(raw.get("source"), str):
        out["source"] = raw["source"]
    return out


def load_contract(root: Path, config: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str | None]:
    path = contract_path(root, config)
    if not path.exists():
        return None, None
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ConfigError(f"cannot parse contract {path}: {exc}") from exc
    return validate_contract_data(raw), sha256_file(path)


def collect_nodeids(root: Path, config: dict[str, Any]) -> list[str]:
    from .runner import isolate_pytest_config, pytest_bootstrap_argv, split_pytest_command

    parts = split_command(config["test_command"])
    if not parts:
        raise ConfigError("test_command is empty")
    resolved_root = Path(root).resolve()
    pytest_args = split_pytest_command(parts)
    if pytest_args is None:
        raise ConfigError("contract collection requires a pytest test_command")
    argv = pytest_bootstrap_argv(pytest_args + ["--collect-only", f"--rootdir={resolved_root}"])
    if not any(a in {"-q", "-qq", "--quiet", "-v", "-vv"} for a in pytest_args):
        argv.append("-q")
    root = resolved_root
    argv = isolate_pytest_config(argv, root)
    env = build_env(root)
    try:
        proc = subprocess.run(argv, cwd=str(root), env=env, capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        raise ConfigError("pytest collection timed out") from exc
    except OSError as exc:
        raise ConfigError(f"cannot run test command for collection: {exc}") from exc
    nodes: list[str] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if ".py::" in line and not line.startswith(("{", "=", "!")):
            nodes.append(line)
    return nodes


def matching_nodes(test_ref: str, nodeids: list[str]) -> list[str]:
    if not test_ref:
        return []
    return [n for n in nodeids if n == test_ref or n.startswith(test_ref + "[") or n.startswith(test_ref + "::")]


def cover_criteria(contract: dict[str, Any], nodeids: list[str]) -> list[dict[str, Any]]:
    results = []
    for crit in contract["criteria"]:
        ref = crit["test_ref"]
        if not ref:
            results.append({**crit, "status": "UNCOVERED", "reason": "missing test_ref", "matched": []})
            continue
        matched = matching_nodes(ref, nodeids)
        if not matched:
            results.append({**crit, "status": "UNCOVERED", "reason": f"test_ref not found: {ref}", "matched": []})
        else:
            results.append({**crit, "status": "COVERED", "reason": "test_ref collected", "matched": matched})
    return results


def evaluate_criteria(
    contract: dict[str, Any], node_results: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    nodeids = list(node_results.keys())
    results = []
    for crit in contract["criteria"]:
        ref = crit["test_ref"]
        if not ref:
            results.append({**crit, "status": "UNCOVERED", "reason": "missing test_ref", "matched": []})
            continue
        matched = matching_nodes(ref, nodeids)
        if not matched:
            results.append({**crit, "status": "UNCOVERED", "reason": f"test_ref not executed: {ref}", "matched": []})
            continue
        bad = [n for n in matched if node_results[n].get("outcome") != "passed"]
        if bad:
            results.append({
                **crit, "status": "FAILED",
                "reason": "failing test: " + ", ".join(bad), "matched": matched,
            })
        else:
            results.append({**crit, "status": "PASSED", "reason": "test passed", "matched": matched})
    return results


def contract_check(root: Path, config: dict[str, Any]) -> dict[str, Any]:
    contract, _ = load_contract(root, config)
    if contract is None:
        raise ConfigError(f"contract not found: {contract_path(root, config)}")
    nodeids = collect_nodeids(root, config)
    criteria = cover_criteria(contract, nodeids)
    uncovered = [c["id"] for c in criteria if c["status"] != "COVERED"]
    return {
        "schema": "doneproof/contract-check@1",
        "contract_id": contract["id"],
        "criteria": criteria,
        "uncovered": uncovered,
        "ok": not uncovered,
    }


def _infer_kind(text: str) -> str:
    low = text.lower()
    if re.search(r"\b(must not|must never|shall not|never)\b|不得|不能|禁止", low):
        return "forbidden"
    if re.search(r"continue to pass|still pass|regression|继续通过|不回归|回归", low):
        return "regression"
    if re.search(r"\b(always|for all|for every|for any|invariant|at least|at most|bounds?)\b|所有|任意|始终|总是|范围|不低于|不高于|>=", low):
        return "property"
    return "example"


def _extract_requirements(markdown: str) -> list[str]:
    lines = markdown.splitlines()
    in_fence = False
    checkboxes: list[str] = []
    bullets: list[str] = []
    paragraphs: list[str] = []
    current_para: list[str] = []
    heading = ""
    for raw in lines:
        line = raw.rstrip()
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if not line.strip():
            if current_para:
                paragraphs.append(" ".join(current_para))
                current_para = []
            continue
        if re.match(r"^\s*#{1,6}\s+", line):
            if current_para:
                paragraphs.append(" ".join(current_para))
                current_para = []
            heading = re.sub(r"^\s*#{1,6}\s+", "", line).strip()
            continue
        if re.match(r"^\s*([-*_])\1{2,}\s*$", line):
            continue
        m_check = re.match(r"^\s*[-*+]\s+\[[ xX]\]\s+(.+)$", line)
        m_bullet = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+(.+)$", line)
        if m_check:
            checkboxes.append(m_check.group(1).strip())
            continue
        if m_bullet:
            text = m_bullet.group(1).strip()
            if not text.lower().startswith(("note:", "example:")):
                bullets.append(text)
            continue
        if not line.lstrip().startswith(("|", ">", "<!--")):
            current_para.append(line.strip())
    if current_para:
        paragraphs.append(" ".join(current_para))

    items = list(checkboxes)
    for extra in bullets:
        if extra not in items and not any(extra in x for x in items):
            items.append(extra)
    if not items:
        joined = " ".join(paragraphs)
        for sentence in re.split(r"(?<=[.!?。！？])\s+|(?<=[。！？])", joined):
            s = sentence.strip(" -\t")
            if len(s) >= 8:
                items.append(s)
    if not items and heading:
        items.append(heading)
    cleaned = []
    for item in items:
        item = re.sub(r"\s+", " ", item).strip()
        if item and item not in cleaned:
            cleaned.append(item)
    return cleaned


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return slug[:48] or "contract"


def generate_contract_from_markdown(markdown: str, source_name: str) -> dict[str, Any]:
    requirements = _extract_requirements(markdown)
    if not requirements:
        raise ConfigError("no requirements found in issue document")
    criteria = []
    for i, req in enumerate(requirements, start=1):
        criteria.append({
            "id": f"C{i}",
            "kind": _infer_kind(req),
            "statement": req,
            "test_ref": "",
        })
    first_heading = ""
    for line in markdown.splitlines():
        m = re.match(r"^\s*#\s+(.+)$", line)
        if m:
            first_heading = m.group(1).strip()
            break
    return {
        "schema": CONTRACT_SCHEMA,
        "id": "draft-" + _slug(Path(source_name).stem or first_heading),
        "source": source_name,
        "criteria": criteria,
    }


def _llm_generate(markdown: str, source_name: str) -> dict[str, Any] | None:
    key = os.environ.get("DONEPROOF_LLM_API_KEY")
    if not key:
        return None
    base = os.environ.get("DONEPROOF_LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("DONEPROOF_LLM_MODEL", "gpt-4o-mini")
    prompt = (
        "Convert this issue into YAML for the DoneProof contract schema. Return YAML only, with keys "
        "schema: doneproof/contract@1, id, source, criteria (list of id, kind in "
        "example|property|invariant|forbidden|regression, statement, test_ref). Leave test_ref as an empty "
        "string unless the issue names an exact pytest node id.\n\nISSUE:\n" + markdown
    )
    body = json.dumps({
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": "You draft executable contracts. Never claim tests exist."},
            {"role": "user", "content": prompt},
        ],
    }).encode("utf-8")
    req = urllib.request.Request(
        base + "/chat/completions", data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    content = payload["choices"][0]["message"]["content"].strip()
    content = re.sub(r"^```(?:ya?ml)?\s*", "", content)
    content = re.sub(r"\s*```$", "", content)
    raw = yaml.safe_load(content)
    if isinstance(raw, dict):
        raw.setdefault("schema", CONTRACT_SCHEMA)
        raw.setdefault("source", source_name)
        if isinstance(raw.get("criteria"), list):
            for c in raw["criteria"]:
                if isinstance(c, dict):
                    c.setdefault("test_ref", "")
        return validate_contract_data(raw)
    return None


def new_contract(
    root: Path, from_path: Path, out_path: Path, no_llm: bool = False, offline: bool = False
) -> tuple[dict[str, Any], str | None, bool]:
    try:
        markdown = from_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read issue file {from_path}: {exc}") from exc
    contract = None
    warning = None
    llm_used = False
    if not no_llm and not offline and os.environ.get("DONEPROOF_LLM_API_KEY"):
        try:
            contract = _llm_generate(markdown, str(from_path))
            if contract is None:
                warning = "LLM returned no contract; used deterministic template"
            else:
                llm_used = True
        except Exception as exc:
            warning = f"LLM draft failed ({exc}); used deterministic template"
    if contract is None:
        contract = generate_contract_from_markdown(markdown, str(from_path))
    validate_contract_data(contract)
    text = "# DoneProof contract draft. Fill test_ref values before running 'doneproof contract check'.\n"
    text += yaml.safe_dump(contract, sort_keys=False, allow_unicode=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8", newline="\n")
    return contract, warning, llm_used
